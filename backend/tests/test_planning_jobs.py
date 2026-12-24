"""Real PostgreSQL, uncommitted jobs invisible to any running development worker."""

from contextlib import nullcontext

import pytest
from sqlalchemy import text
from test_navigation import login
from test_task_store import URL, post

from app.db import engine
from app.planning import dispatch, jobs
from app.planning.machine import Command
from app.planning.store import Store


def command(store, tid, action, **kw):
    t = store.load(tid, lock=True)
    new = store.machine.resume(
        Command(task_id=tid, expected_revision=t.revision, action=action, **kw)
    )
    store.save(new, action, actor="user")
    return new


@pytest.fixture
def batch(turn, monkeypatch):
    api = login(turn)
    tid = post(api, URL, turn, month="2027-01")["id"]
    assert api.get(f"{URL}/{tid}/jobs").json() == []
    with engine.connect() as conn:
        store = Store(conn, str(turn), write=True)
        monkeypatch.setattr(jobs, "transaction", lambda: nullcontext(conn))
        monkeypatch.setattr(dispatch, "transaction", lambda: nullcontext(conn))
        command(store, tid, "generate", confirmed=True)
        yield tid, store


def change(store, j, sql):
    store.conn.execute(
        text(
            "UPDATE planning_job SET "
            + sql
            + " WHERE operation_id=:operation_id AND strategy=:strategy"
        ),
        j,
    )


def take(tid):
    group = [jobs.claim(str(i), tid) for i in range(3)]
    assert len({j["strategy"] for j in group}) == 3
    assert jobs.claim("extra", tid) is None
    return group


def test_expiry_and_fencing(batch):
    tid, store = batch
    a, b, c = take(tid)
    assert jobs.renew(a)
    assert not jobs.renew({**a, "generation": 99})
    change(store, a, "lease_until=now()-interval '1 second'")
    assert not jobs.renew(a) and not jobs.settle(a, "[]")
    jobs.sweep(tid)
    assert not jobs.claim("early", tid)
    change(store, a, "available_at=now()")
    new = jobs.claim("replacement", tid)
    assert new["attempt"] == 2 and new["lease_token"] != a["lease_token"]
    assert not jobs.settle(a, "[]")
    assert jobs.renew(new)
    command(store, tid, "cancel")
    for j in [new, b, c]:
        assert not jobs.renew(j) and not jobs.settle(j, "[]")
    assert not dispatch.merge_ready(tid)


def test_backoff_and_timeout(batch):
    tid, store = batch
    a, b, c = take(tid)
    for delay in (2, 10, 30):
        assert jobs.settle(a)
        assert (
            store.conn.scalar(
                text("""SELECT extract(epoch from available_at-now()) FROM planning_job
            WHERE operation_id=:operation_id AND strategy=:strategy AND status='retry'"""),
                a,
            )
            == delay
        )
        change(store, a, "available_at=now()")
        a = jobs.claim("next", tid)
    assert a["attempt"] == 4 and jobs.settle(a)
    change(store, b, "started_at=now()-interval '6 minutes'")
    assert not jobs.renew(b)
    change(store, c, "created_at=now()-interval '31 minutes'")
    assert not jobs.settle(c, "[]")
    jobs.sweep(tid)
    assert not dispatch.merge_ready(tid)
    change(store, b, "created_at=now()-interval '31 minutes'")
    jobs.sweep(tid)
    assert dispatch.merge_ready(tid)
    t = store.load(tid)
    assert t.status == "failed" and t.state.last_error.code == "NO_VALID_PLAN"
    assert not dispatch.merge_ready(tid)


def test_partial_duplicate_and_manual_retry(batch):
    tid, store = batch
    a, b, c = take(tid)
    dispatch.execute_job(b)
    raw = store.conn.scalar(
        text("""SELECT result::text FROM planning_job
        WHERE operation_id=:operation_id AND strategy=:strategy"""),
        b,
    )
    assert raw and jobs.settle(a, raw)
    assert not dispatch.merge_ready(tid)
    assert jobs.settle(c, "[]")
    assert dispatch.merge_ready(tid) and not dispatch.merge_ready(tid)
    t = store.load(tid)
    assert t.revision == 3 and t.state.failed_strategies == (c["strategy"],)
    (cid,) = t.state.candidate_ids
    assert store.machine._labels[tid, cid] == (a["strategy"], b["strategy"])
    command(store, tid, "retry_strategy", strategy=c["strategy"])
    retry = jobs.claim("one", tid)
    assert retry["strategy"] == c["strategy"] and not jobs.claim("two", tid)
    assert retry["generation"] == c["generation"] and retry["operation_id"] != c["operation_id"]
    dispatch.execute_job(retry)
    assert dispatch.merge_ready(tid)
    t = store.load(tid)
    assert cid in t.state.candidate_ids and not t.state.failed_strategies


def test_heartbeat_stops_solver_after_lease_loss(batch, monkeypatch):
    from unittest.mock import MagicMock

    tid, store = batch
    job = jobs.claim("slow", tid)
    child = MagicMock()
    child.__enter__.return_value = child
    child.poll.return_value = None
    inputs = []

    def wait(payload, timeout):
        inputs.append(payload)
        assert timeout == 15
        if len(inputs) == 2:
            change(store, job, "lease_until=now()-interval '1 second'")
        raise dispatch.subprocess.TimeoutExpired("solver", timeout)

    child.communicate.side_effect = wait
    monkeypatch.setattr(dispatch.subprocess, "Popen", lambda *args, **kwargs: child)
    dispatch.execute_job(job)
    assert len(inputs) == 2 and inputs[0] and inputs[1] is None
    child.kill.assert_called_once()
    child.wait.assert_called_once()
    assert not jobs.settle(job, "[]")
