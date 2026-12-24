"""Exercise the real database only in the dedicated demo workspace."""

import asyncio
import os
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from app.db import engine, verify_target
from app.inputs.samples import seed_inputs
from app.main import app

BASE = "inputs/2027-01"
CASES = [
    ({"kind": "demand", "code": "x", "quantity": 0}, {"quantity": 10}),
    (
        {"kind": "capacity", "code": "l3", "daily_capacity": 5, "products": ["x", "b"]},
        {"daily_capacity": 8},
    ),
    ({"kind": "calendar", "work_date": "2027-02-01", "is_working": False}, {"is_working": True}),
    ({"kind": "priority", "code": "x", "priority": "high"}, {"priority": "low"}),
]


@pytest.mark.skipif(os.getenv("FORGEPILOT_MODE") != "demo", reason="demo only")
def test_inputs() -> None:
    users = [uuid4().hex, uuid4().hex]

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test/api/v1/",
            headers={"X-ForgePilot": "web"},
        ) as api:
            assert (await api.get(BASE)).status_code == 401
            other = ""
            for idx, user in enumerate(users):
                creds = {"username": user, "password": uuid4().hex}
                (await api.post("auth/register", json=creds)).raise_for_status()
                (await api.post("auth/login", json=creds)).raise_for_status()
                data = (await api.get(BASE)).json()
                assert sum(row["quantity"] for row in data["demand"]) == 800
                assert sum(row["daily_capacity"] for row in data["capacity"]) == 350
                assert [r["work_date"] for r in data["calendar"] if r["is_working"]] == [
                    "2027-01-04",
                    "2027-01-05",
                ]
                assert len(data["priority"]) == 3 and len(data["calendar"]) == 31
                if idx:
                    assert (await api.delete(other)).status_code == 404
                    assert (await api.put(other, json=CASES[0][0])).status_code == 404
                    break
                other = BASE + "/demand/" + data["demand"][0]["id"] + "?revision=1"
                for payload, change in CASES:
                    kind = payload["kind"]
                    month = "inputs/2027-02" if kind == "calendar" else BASE
                    result = await api.post(month, json=payload)
                    assert result.status_code == 201, result.text
                    rid = result.json()["id"]
                    url = f"{month}/{kind}/{rid}?revision="
                    assert (await api.post(month, json=payload)).status_code == 409
                    assert (await api.put(url + "1", json={**payload, **change})).json()[
                        "revision"
                    ] == 2
                    assert (await api.put(url + "1", json=payload)).status_code == 409
                    assert (await api.delete(url + "1")).status_code == 409
                    row = next(r for r in (await api.get(month)).json()[kind] if r["id"] == rid)
                    assert change.items() <= row.items()
                    assert (await api.delete(url + "2")).is_success
                    assert (await api.delete(url + "2")).status_code == 404
                for payload in [
                    {**CASES[0][0], "quantity": -1},
                    {**CASES[0][0], "quantity": True},
                    {**CASES[0][0], "workspace_id": "demo"},
                    {**CASES[1][0], "products": ["x", "X"]},
                    CASES[2][0],
                    {**CASES[3][0], "priority": "other"},
                ]:
                    assert (await api.post(BASE, json=payload)).status_code == 422
                assert (await api.get("inputs/2027-13")).status_code == 422
                assert (await api.delete(other)).is_success
                with engine.begin() as conn:
                    verify_target(conn)
                    space = conn.execute(
                        text("SELECT workspace_id FROM chat_user WHERE username=:u"), {"u": user}
                    ).scalar_one()
                    seed_inputs(conn, space)
                assert len((await api.get(BASE)).json()["demand"]) == 2
                other = BASE + "/demand/" + data["demand"][1]["id"] + "?revision=1"
                await api.post("auth/logout")

    try:
        asyncio.run(run())
    finally:
        with engine.begin() as conn:
            verify_target(conn)
            for user in users:
                space = conn.scalar(
                    text("DELETE FROM chat_user WHERE username=:u RETURNING workspace_id"),
                    {"u": user},
                )
                if space:
                    conn.execute(text("DELETE FROM workspace WHERE id=:s"), {"s": space})
