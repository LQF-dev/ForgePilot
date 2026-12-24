"""Integration test against the project's migrated demo database."""

import asyncio
import os
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from app.db import engine, verify_target
from app.main import app


@pytest.mark.skipif(os.getenv("FORGEPILOT_MODE") != "demo", reason="demo only")
def test_chat() -> None:
    users = [uuid4().hex, uuid4().hex]

    async def exercise() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/"
        ) as client:
            assert (await client.post("conversations", json={"title": "test"})).status_code == 403
            client.headers.update({"X-ForgePilot": "web"})
            assert (await client.get("me")).status_code == 401
            for name in users:
                creds = {"username": name, "password": uuid4().hex}
                assert (await client.post("auth/register", json=creds)).is_success
                assert (await client.post("auth/login", json=creds)).is_success
                if name == users[0]:
                    cid = (await client.post("conversations", json={"title": "demo"})).json()["id"]
                    path = f"conversations/{cid}/turns"
                    key = {"Idempotency-Key": str(uuid4())}
                    body = {"question": "四月"}
                    first = await client.post(path, headers=key, json=body)
                    tid = first.json()["id"]
                    assert (await client.post(path, headers=key, json=body)).json() == first.json()
                    assert (
                        await client.post(path, headers=key, json={"question": "五月"})
                    ).status_code == 409
                    assert (await client.post(f"turns/{tid}/cancel")).is_success
                    row = (await client.get(path)).json()[0]
                    assert row["status"] == "cancelled"
                    events = (
                        await client.get(
                            f"turns/{tid}/events", headers={"Last-Event-ID": str(row["seq"] - 1)}
                        )
                    ).text
                    assert events.count("event:") == 1 and "turn.done" in events
                    assert len((await client.get("conversations?q=四月")).json()) == 1
                else:
                    assert (await client.get(path)).status_code == 404
                    assert (await client.get(f"turns/{tid}/events")).status_code == 404
                    assert (await client.delete(f"conversations/{cid}")).status_code == 404
                assert (await client.post("auth/logout")).is_success
                assert (await client.get("me")).status_code == 401

    try:
        asyncio.run(exercise())
    finally:
        with engine.begin() as conn:
            verify_target(conn)
            for name in users:
                space = conn.scalar(
                    text("DELETE FROM chat_user WHERE username=:n RETURNING workspace_id"),
                    {"n": name},
                )
                if space:
                    conn.execute(text("DELETE FROM workspace WHERE id=:s"), {"s": space})
