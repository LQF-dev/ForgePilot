"""Opt-in black-box test. Uses the running demo API and worker."""

import json
import os
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from app.db import engine, verify_target


@pytest.mark.skipif(
    os.getenv("FORGEPILOT_MODE") != "demo" or os.getenv("FP_TEST_LIVE") != "1",
    reason="local demo must be running",
)
def test_resume_live() -> None:
    credentials = {"username": uuid4().hex, "password": uuid4().hex}
    host = "127.0.0.1:15173"
    if os.getenv("FORGEPILOT_REHEARSAL") == "1":
        host = "127.0.0.1:15174"
    elif os.getenv("FORGEPILOT_CONTAINER") == "1":
        host = "web"
    with httpx.Client(
        base_url=f"http://{host}/api/v1/",
        headers={"X-ForgePilot": "web"},
        timeout=12,
        trust_env=False,
    ) as api:
        api.post("auth/register", json=credentials).raise_for_status()
        try:
            api.post("auth/login", json=credentials).raise_for_status()
            cid = api.post("conversations", json={"title": "resume"}).json()["id"]
            history = f"conversations/{cid}/turns"
            tid = api.post(
                history,
                json={"question": "查询2027年1月产品A的需求"},
                headers={"Idempotency-Key": str(uuid4())},
            ).json()["id"]
            path = f"turns/{tid}/events"
            parts = []
            events = []
            seq = 0
            for attempt in range(2):
                with api.stream("GET", path, headers={"Last-Event-ID": str(seq)}) as response:
                    response.raise_for_status()
                    assert "text/event-stream" in response.headers["content-type"]
                    for line in response.iter_lines():
                        if line.startswith("id: "):
                            assert int(line[4:]) == seq + 1
                            seq += 1
                        if line.startswith("data: "):
                            payload = json.loads(line[6:])
                            if "id" in payload:
                                events.append(payload)
                                if attempt == 0:
                                    assert payload["args"] == {"month": "2027-01", "product": "A"}
                                    break
                            if "text" in payload:
                                parts.append(payload["text"])
            assert len(parts) > 1
            api.post("auth/logout").raise_for_status()
            api.post("auth/login", json=credentials).raise_for_status()
            turn = api.get(history).json()[0]
            assert turn["status"] == "completed"
            assert turn["answer"] == "".join(parts)
            assert seq == turn["seq"]
            assert events == turn["tool_events"]
            assert len(events) == 2 and events[0]["id"] == events[1]["id"]
            assert events[1]["result"]["total_units"] == 300
            api.post(f"turns/{tid}/feedback", json={"feedback": 1}).raise_for_status()
            assert api.get(history).json()[0]["feedback"] == 1
            api.patch(f"conversations/{cid}", json={"title": "renamed"}).raise_for_status()
            assert api.get("conversations").json()[0]["title"] == "renamed"
            api.delete(f"conversations/{cid}").raise_for_status()
            assert api.get(history).status_code == 404
        finally:
            with engine.begin() as conn:
                verify_target(conn)
                space = conn.scalar(
                    text("DELETE FROM chat_user WHERE username=:n RETURNING workspace_id"),
                    {"n": credentials["username"]},
                )
                if space:
                    conn.execute(text("DELETE FROM workspace WHERE id=:s"), {"s": space})
