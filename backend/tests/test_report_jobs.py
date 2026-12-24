"""Exercise PostgreSQL leases and failures inside an isolated transaction, plus live API replay."""

from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_navigation import login
from test_reports import candidate, confirm
from test_task_store import URL, advance, comparison

from app.planning.jobs import transaction
from app.planning.machine import Rejected
from app.planning.service import Decision, resume
from app.planning.store import Store
from app.reports import worker
from app.reports.center import archive, detail
from app.reports.jobs import download, progress


@pytest.fixture
def run(turn, monkeypatch):
    api = login(turn)
    t = comparison(api, turn)
    confirm(api, t, turn)
    tid = t["id"]
    # Keep these deliberate faults invisible to an independently running dev worker.
    with transaction() as conn:

        @contextmanager
        def isolated():
            with conn.begin_nested():
                yield conn

        monkeypatch.setattr(worker, "transaction", isolated)

        def read():
            return Store(conn, str(turn)).load(tid)

        def send(action, **args):
            with conn.begin_nested():
                return resume(
                    Store(conn, str(turn), write=True),
                    tid,
                    Decision(
                        action=action,
                        expected_revision=read().revision,
                        conversation_id=turn,
                        **args,
                    ),
                )

        sent = send("export", baseline=candidate(t))
        rid = sent["state"]["pending"]["operation_id"]
        yield conn, tid, rid, read, send, Store(conn, str(turn))


def due(conn, rid):
    conn.execute(
        text("UPDATE report_job SET available_at=now() WHERE report_id=:id AND status='retry'"),
        {"id": rid},
    )


@pytest.mark.parametrize("broken", ["xlsx", "pdf"])
def test_only_failed_format(run, broken, monkeypatch):
    conn, tid, rid, read, send, store = run
    original = worker.render
    good = "pdf" if broken == "xlsx" else "xlsx"

    def fail(result, fmt):
        assert result.report.baseline
        if fmt == broken:
            raise ValueError("fake private data")
        return original(result, fmt)

    monkeypatch.setattr(worker, "render", fail)
    pending = detail(store, rid)
    assert pending["analysis"] is None and pending["tables"] == []
    assert archive(store, None, "running", 0, 10)["total"] == 1
    assert worker.execute(worker.claim("first", tid))
    assert read().status == "running"
    for _ in range(4):
        job = worker.claim("first", tid)
        assert job and worker.execute(job)
        due(conn, rid)
    assert worker.merge(tid)
    events = conn.execute(
        text(
            "SELECT action,outcome,details FROM audit_event WHERE resource=:rid AND trace_id=:tid"
        ),
        {"rid": rid, "tid": tid},
    ).all()
    assert "fake private data" not in str(events)
    assert any(e.action == f"report.{broken}.failed" and e.outcome == "failed" for e in events)
    assert any(e.action == f"report.{good}.succeeded" for e in events)
    error = read()
    assert error.stage == "plan_confirmed" and error.status == "failed"
    assert error.state.last_error.code == "REPORT_PARTIAL"
    assert error.state.plan_id and not error.state.report_id
    assert "fake private data" not in str(progress(store, tid))
    index = archive(store, "2027-01", "partial", 0, 10)
    assert index["total"] == 1 and index["items"][0]["id"] == rid
    partial = detail(store, rid)
    assert partial["outcome"] == "partial" and len(partial["tables"]) == 15
    successful = download(store, rid, good)
    with pytest.raises(Rejected):
        download(store, rid, broken)
    for action, params in [
        ("retry", {"format": good}),
        ("retry", {"provider": "demo"}),
        ("finish", {}),
        ("dismiss_error", {}),
    ]:
        with pytest.raises(Rejected):
            send(action, **params)
        assert read() == error
    monkeypatch.setattr(worker, "render", original)
    send("retry", format=broken)
    assert read().state.pending.attempt == 2 and read().state.pending.operation_id != rid
    job = worker.claim("replacement", tid)
    assert job["step"] == broken and worker.execute(job)
    assert worker.merge(tid) and not worker.merge(tid)
    assert read().stage == "report_exported" and read().state.report_id == rid
    assert download(store, rid, good) == successful
    finished = detail(store, rid)
    assert finished["tables"] == partial["tables"] and finished["outcome"] == "completed"
    assert len(finished["versions"]) == 1 and finished["history"][1]["action"] == "retry_export"
    assert {s["step"]: s["total_attempts"] for s in progress(store, tid)} == {
        "analysis": 1,
        good: 1,
        broken: 4,
    }


def test_expired_lease_and_merge_after_restart(run):
    conn, tid, rid, read, send, store = run
    old = worker.claim("old", tid)
    assert worker.renew(old) and not worker.claim("other", tid)
    conn.execute(
        text(
            "UPDATE report_job SET lease_until=now()-interval '1 second' WHERE report_id=:id AND step='analysis'"
        ),
        {"id": rid},
    )
    worker.recover(tid)
    assert not worker.claim("new", tid)
    due(conn, rid)
    fresh = worker.claim("new", tid)
    assert fresh["lease_token"] != old["lease_token"]
    assert not worker.renew(old) and not worker.settle(old)
    assert worker.execute(fresh)
    first = worker.claim("slot1", tid)
    second = worker.claim("slot2", tid)
    assert first["step"] != second["step"] and not worker.claim("third", tid)
    assert worker.execute(first) and not worker.merge(tid)
    assert worker.execute(second)
    assert read().status == "running"
    worker.recover(tid)
    assert worker.merge(tid) and read().status == "completed"
    assert download(store, rid, "pdf").startswith(b"%PDF")
    with pytest.raises(Rejected):
        send("export")


def test_failed_analysis_blocks_files_until_retry(run):
    conn, tid, rid, read, send, store = run
    for _ in range(3):
        assert worker.settle(worker.claim("problem", tid), code="ANALYSIS_ERROR")
        due(conn, rid)
    worker.recover(tid)
    assert worker.merge(tid) and read().state.last_error.code == "REPORT_FAILED"
    assert [row["total_attempts"] for row in progress(store, tid)] == [3, 0, 0]
    with pytest.raises(Rejected):
        send("retry", format="xlsx")
    send("retry")
    for _ in range(3):
        assert worker.execute(worker.claim("new", tid))
    assert worker.merge(tid) and read().stage == "report_exported"


def test_export_api_replay_and_scope(turn, other_turn):
    api = login(turn)
    t = comparison(api, turn)
    advance(api, t, turn, "export", status=409)
    confirm(api, t, turn)
    path = URL + "/" + t["id"]
    latest = api.get(path).json()
    advance(api, latest, turn, "export", baseline={"plan_id": "a" * 32}, status=404)
    assert api.get(path).json() == latest
    key = uuid4()
    result = advance(api, latest, turn, "export", format="xlsx", key=key)
    assert result["status"] == "running"
    assert advance(api, latest, turn, "export", format="xlsx", key=key) == result
    advance(api, latest, turn, "export", format="pdf", key=key, status=409)
    advance(api, latest, turn, "export", status=409)
    rid = result["state"]["pending"]["operation_id"]
    url = f"/api/v1/reports/{rid}/files/"
    assert login(other_turn).get(url + "xlsx").status_code == 404
    assert api.get(url + "pdf").status_code == 404
    import time

    for _ in range(80):
        job = worker.claim("new-process", t["id"])
        if job:
            worker.execute(job)
        worker.merge(t["id"])
        if api.get(path).json()["status"] != "running":
            break
        time.sleep(0.1)
    assert login(turn).get(path).json()["state"]["report_id"] == rid
    assert api.get(url + "xlsx").content.startswith(b"PK")
    assert login(other_turn).get(url + "xlsx").status_code == 404
    assert len(api.get(path + "/jobs").json()) == 2
