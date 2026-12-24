from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth import digest
from app.db import engine
from app.main import app
from app.tools.demo import answer, propose
from app.tools.executor import execute

batch = (
    "把2027年1月产品A的需求从473改为350件，L1的日产能改为220件，6日改为开工，产品B的优先级改为低"
)
inputs = "/api/v1/inputs/2027-01"
versions = "/api/v1/input-versions/2027-01"
confirm = {"action": "confirm", "base_version": 1}


def setup_turn(turn: UUID) -> tuple[TestClient, str]:
    client = TestClient(app, headers={"X-ForgePilot": "web"})
    token = uuid4().hex
    client.cookies.set("fp_session", token)
    assert execute(turn, propose(batch))[0]["count"] == 4
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO chat_session(digest,user_id) VALUES (:digest,:id)"),
            {"digest": digest(token), "id": turn},
        )
        draft = conn.scalar(text("SELECT id FROM input_draft WHERE turn_id=:t"), {"t": turn})
        conn.execute(text("UPDATE chat_turn SET status='completed' WHERE id=:id"), {"id": turn})
    return client, f"/api/v1/input-drafts/{draft}/decision"


def test_decision(turn: UUID) -> None:
    client, url = setup_turn(turn)
    history = f"/api/v1/conversations/{turn}/turns"
    initial = client.get(history).json()[0]
    assert initial["draft"]["status"] == "pending"
    assert len(initial["tool_events"]) == 8
    assert all(e["result"]["pending"] for e in initial["tool_events"][4:])
    before = client.get(inputs).json()
    assert before["demand"][0]["quantity"] == 473
    assert client.post(url, json={**confirm, "changes": []}).status_code == 422
    assert client.post(url, json={**confirm, "base_version": 2}).status_code == 409
    assert (
        TestClient(app, headers={"X-ForgePilot": "web"}).post(url, json=confirm).status_code == 401
    )
    with ThreadPoolExecutor(2) as pool:
        receipts = list(pool.map(lambda _: client.post(url, json=confirm).json(), range(2)))
    assert receipts[0] == receipts[1] == client.get(history).json()[0]["draft"]
    assert receipts[0]["applied_version"] == 2
    assert client.get(history).json()[0]["tool_events"] == initial["tool_events"]
    now = client.get(inputs).json()
    assert now["demand"][0]["quantity"] == 350
    assert now["capacity"][0]["daily_capacity"] == 220
    assert now["capacity"][0]["products"] == ["A", "B"]
    assert now["calendar"][5]["is_working"]
    assert now["priority"][1]["priority"] == "low"
    assert client.get(versions + "/1").json() == before
    assert client.get(versions + "/2").json() == now
    assert [v["version"] for v in client.get(versions).json()] == [2, 1]
    assert client.post(url, json={**confirm, "action": "cancel"}).status_code == 409


@pytest.mark.parametrize("case", ["cancel", "expiry", "manual", "revision"])
def test_blocked(turn: UUID, case: str) -> None:
    client, url = setup_turn(turn)
    expected = 409
    if case == "cancel":
        assert (
            client.post(url, json={**confirm, "action": "cancel"}).json()["status"] == "cancelled"
        )
    if case == "manual":
        assert (
            client.post(inputs, json={"kind": "demand", "code": "X", "quantity": 2}).json()[
                "version"
            ]
            == 2
        )
    with engine.begin() as conn:
        if case == "expiry":
            conn.execute(
                text("UPDATE input_draft SET expires_at=now() WHERE turn_id=:id"), {"id": turn}
            )
            expected = 410
        if case == "revision":
            conn.execute(
                text(
                    "UPDATE product_priority SET revision=revision+1 WHERE workspace_id=:s AND code='B'"
                ),
                {"s": "test-" + turn.hex},
            )
    before = client.get(inputs).json()
    assert client.post(url, json=confirm).status_code == expected
    assert client.get(inputs).json() == before
    state = client.get(f"/api/v1/conversations/{turn}/turns").json()[0]["draft"]["status"]
    assert state == {"expiry": "expired", "cancel": "cancelled"}.get(case, "conflict")
    assert client.get(versions).json()[0]["version"] == (2 if case == "manual" else 1)


def test_ownership(turn: UUID, other_turn: UUID) -> None:
    owner, url = setup_turn(turn)
    other, _ = setup_turn(other_turn)
    assert other.post(url, json=confirm).status_code == 404
    assert other.get(f"/api/v1/conversations/{turn}/turns").status_code == 404
    assert other.get(f"/api/v1/turns/{turn}/events").status_code == 404
    assert owner.post(url, json=confirm).json()["applied_version"] == 2
    assert other.get(versions + "/2").status_code == 404


def test_preview_guards(turn: UUID) -> None:
    for question in [
        batch.replace("473", "300"),
        batch.replace("产品B", "产品Z"),
        batch + "，产品A需求改为20件",
    ]:
        assert execute(turn, propose(question))[0]["error"]
    assert "不会提交" in answer(turn, [{"content": "确认"}])
    with engine.connect() as conn:
        assert not conn.scalar(text("SELECT id FROM input_draft WHERE turn_id=:t"), {"t": turn})
