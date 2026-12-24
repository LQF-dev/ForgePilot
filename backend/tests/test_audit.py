from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_drafts import confirm, setup_turn
from test_navigation import login
from test_rbac import demote
from test_task_store import comparison

from app.audit import record
from app.db import engine

url = "/api/v1/audit"


def test_draft_chain_and_privacy(turn, other_turn):
    client, path = setup_turn(turn)
    for _ in range(2):
        assert client.post(path, json=confirm).status_code == 200
    response = client.get(url, params={"ref": str(turn)})
    rows = response.json()["items"]
    actions = [r["action"] for r in rows]
    assert actions.count("input.apply") == 4
    assert actions.count("draft.applied") == 1
    assert actions.count("tool.start") == actions.count("tool.result") == 4
    assert all(r["trace_id"] == str(turn) for r in rows)
    assert all("args" not in r["details"] and "result" not in r["details"] for r in rows)
    assert all(
        set(r["details"]) <= {"tool", "call_id", "matched", "count", "fields"}
        for r in rows
        if r["action"].startswith("tool.")
    )
    assert "quantity" in response.text and "password" not in response.text
    assert login(other_turn).get(url, params={"ref": str(turn)}).json()["items"] == []
    first = client.get(url, params={"limit": 2}).json()
    second = client.get(url, params={"limit": 2, "before": first["next"]}).json()
    assert first["items"] + second["items"] == rows[:4]
    demote(turn)
    assert client.get(url).status_code == 403
    with engine.connect() as c:
        assert (
            c.scalar(
                text("SELECT outcome FROM audit_event WHERE actor_id=:u ORDER BY id DESC LIMIT 1"),
                {"u": turn},
            )
            == "denied"
        )


def test_journal_atomic_and_append_only(turn):
    client = login(turn)
    secret = uuid4().hex
    with pytest.raises(RuntimeError), engine.begin() as c:
        record(c, turn, "input.rollback", turn)
        raise RuntimeError()
    with engine.begin() as c:
        record(
            c, turn, "input.update", turn, password=secret, token=secret, question=secret, version=3
        )
    res = client.get(url, params={"category": "input", "actor": str(turn), "outcome": "success"})
    assert secret not in res.text and len(res.json()["items"]) == 1
    assert res.json()["items"][0]["details"] == {"version": 3}
    for statement in ["UPDATE audit_event SET outcome='failed'", "DELETE FROM audit_event"]:
        with pytest.raises(DBAPIError, match="append only"), engine.begin() as c:
            c.execute(text(statement + " WHERE actor_id=:a"), {"a": turn})


def test_worker_trace(turn):
    client = login(turn)
    task = comparison(client, turn)
    rows = client.get(url, params={"ref": task["id"], "category": "task"}).json()["items"]
    assert [r["details"]["revision"] for r in rows] == [3, 2, 1]
    assert rows[0]["origin"] == "worker" and rows[-1]["origin"] == "user"
    assert "review_token" not in str(rows)
