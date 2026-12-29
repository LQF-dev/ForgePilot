"""Real transactions and SSE replay. No changes to the live worker heartbeat."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from test_navigation import login
from test_planning_jobs import batch  # noqa: F401
from test_report_jobs import run  # noqa: F401
from test_task_store import URL, post

from app import turn_timeout, worker_health
from app.db import engine
from app.events import emit
from app.planning.store import Store
from app.reports import jobs
from app.worker import mark_alive


def age_turn(turn, seconds, status="streaming"):
    with engine.begin() as conn:
        conn.execute(
            text("""UPDATE chat_turn SET status=:status,answer='已有内容',
            updated_at=now()-make_interval(secs=>:seconds) WHERE id=:t"""),
            {"t": turn, "seconds": seconds, "status": status},
        )


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(worker_health, "worker_state", lambda conn: "offline")
    monkeypatch.setattr(turn_timeout, "worker_state", worker_health.worker_state)


def test_heartbeat_thresholds(turn, monkeypatch):
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TEMP TABLE worker_heartbeat(name text, seen_at timestamptz) ON COMMIT DROP"
        )
        monkeypatch.setattr(worker_health, "_started", worker_health.time.monotonic())
        assert worker_health.worker_state(conn) == "unknown"
        monkeypatch.setattr(worker_health, "_started", worker_health.time.monotonic() - 61)
        assert worker_health.worker_state(conn) == "offline"
        for seconds, expected in [
            (0, "online"),
            (20, "suspected"),
            (58, "suspected"),
            (60, "offline"),
        ]:
            conn.exec_driver_sql("DELETE FROM worker_heartbeat")
            conn.execute(
                text(
                    "INSERT INTO worker_heartbeat VALUES ('default',now()-make_interval(secs=>:s))"
                ),
                {"s": seconds},
            )
            assert worker_health.worker_state(conn) == expected


@pytest.mark.parametrize("status", ["queued", "streaming"])
def test_two_subscribers_history_and_retry(turn, offline, monkeypatch, status):
    clients = [login(turn), login(turn)]
    age_turn(turn, 65, status)
    events = f"/api/v1/turns/{turn}/events"
    with ThreadPoolExecutor(2) as pool:
        frames = list(pool.map(lambda c: c.get(events).text, clients))
    assert frames[0] == frames[1] and frames[0].count("event: turn.done") == 1
    api = clients[0]
    history = f"/api/v1/conversations/{turn}/turns"
    row = api.get(history).json()[0]
    assert (row["answer"], row["error"], row["status"]) == (
        "已有内容",
        turn_timeout.INTERRUPTED,
        "failed",
    )
    assert api.get(events, headers={"Last-Event-ID": str(row["seq"])}).text == ""
    assert api.post(f"/api/v1/turns/{turn}/cancel").is_success
    assert api.get(history).json()[0] == row
    key = {"Idempotency-Key": str(uuid4())}
    body = {"question": "重试"}
    assert api.post(history, headers=key, json=body).status_code == 503
    monkeypatch.setattr(worker_health, "worker_state", lambda conn: "online")
    retry = api.post(history, headers=key, json=body)
    assert retry.status_code == 202 and retry.json()["id"] != str(turn)
    monkeypatch.setattr(worker_health, "worker_state", lambda conn: "offline")
    assert api.post(history, headers=key, json=body).json() == retry.json()
    assert api.post("/api/v1/turns/" + retry.json()["id"] + "/cancel").is_success


def test_cancel_and_progress_win(turn, offline):
    api = login(turn)
    with engine.begin() as conn:
        assert not turn_timeout.expire_turns(conn, turn)
    assert api.post(f"/api/v1/turns/{turn}/cancel").is_success
    with engine.begin() as conn:
        assert not turn_timeout.expire_turns(conn, turn)
    assert api.get(f"/api/v1/conversations/{turn}/turns").json()[0]["status"] == "cancelled"


def test_quick_restart_and_stale_plan(turn, monkeypatch):
    monkeypatch.setattr(turn_timeout, "worker_state", lambda conn: "online")
    with engine.begin() as conn:
        emit(conn, turn, "plan.state", {"steps": [{"status": "waiting"}, {"status": "pending"}]})
    age_turn(turn, 65)
    with engine.begin() as conn:
        assert not turn_timeout.expire_turns(conn, turn)
    age_turn(turn, 245)
    api = login(turn)
    frames = api.get(f"/api/v1/turns/{turn}/events").text
    assert frames.count("event: turn.done") == 1
    row = api.get(f"/api/v1/conversations/{turn}/turns").json()[0]
    assert row["error"] == turn_timeout.STALLED
    assert [s["status"] for s in row["plan"]["steps"]] == ["failed", "skipped"]


def test_status_unavailable_preserves_turn(turn, monkeypatch):
    def unavailable(conn):
        raise OperationalError(None, None, Exception("database unavailable"))

    monkeypatch.setattr(turn_timeout, "worker_state", unavailable)
    age_turn(turn, 80)
    with engine.begin() as conn:
        with pytest.raises(OperationalError):
            turn_timeout.expire_turns(conn, turn)
        assert (
            conn.scalar(text("SELECT status FROM chat_turn WHERE id=:t"), {"t": turn})
            == "streaming"
        )


def test_no_new_jobs_or_partial_task_revision_when_offline(turn, offline):
    api = login(turn)
    task = post(api, URL, turn, month="2027-01")
    path = URL + "/" + task["id"]
    post(
        api,
        path + "/resume",
        turn,
        action="generate",
        expected_revision=task["revision"],
        confirmed=True,
        status=503,
    )
    assert api.get(path).json()["revision"] == task["revision"]
    assert api.get(path + "/jobs").json() == []
    with engine.begin() as conn:
        store = Store(conn, str(turn))
        for enqueue in (jobs.add_steps, jobs.requeue):
            with pytest.raises(HTTPException) as exc:
                enqueue(store, uuid4().hex, "both")
            assert exc.value.status_code == 503


@pytest.mark.parametrize(
    "fixture,action", [("batch", "task.worker_resumed"), ("run", "report.worker_resumed")]
)
def test_heartbeat_gap_is_audited_once(request, fixture, action):
    data = request.getfixturevalue(fixture)
    conn, ref = (data[1].conn, data[0]) if fixture == "batch" else (data[0], data[2])
    conn.exec_driver_sql(
        "CREATE TEMP TABLE audit_event (LIKE public.audit_event INCLUDING ALL) ON COMMIT DROP"
    )
    conn.exec_driver_sql(
        "CREATE TEMP TABLE worker_heartbeat(name text PRIMARY KEY, seen_at timestamptz DEFAULT now()) ON COMMIT DROP"
    )
    conn.exec_driver_sql(
        "INSERT INTO worker_heartbeat VALUES ('default',now()-interval '71 seconds')"
    )
    mark_alive(conn)
    mark_alive(conn)
    gap = conn.execute(
        text("""SELECT details->>'elapsed_ms' FROM audit_event
        WHERE action=:a AND resource=:r"""),
        {"a": action, "r": ref},
    ).scalar_one()
    assert int(gap) >= 71000
    assert worker_health.worker_state(conn) == "online"
