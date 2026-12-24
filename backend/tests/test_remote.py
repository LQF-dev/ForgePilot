"""F07. Real PostgreSQL, no live provider and no timing sleeps."""

import json
from dataclasses import asdict

import httpx
import pytest
from sqlalchemy import text
from test_planning_jobs import batch, change, command, take  # noqa: F401

from app.planning import dispatch, jobs, remote
from app.planning.router import job_rows
from app.scheduling.engine import schedule
from app.scheduling.inputs import freeze


@pytest.fixture
def external(batch, monkeypatch):  # noqa: F811
    tid, store = batch
    url = "http://127.0.0.1:18099"
    monkeypatch.setenv("FORGEPILOT_SOLVER_URL", url)
    store.conn.execute(
        text("UPDATE planning_job SET remote_url=:u WHERE task_id=:t AND ordinal=1"),
        {"u": url, "t": tid},
    )
    a, b, c = take(tid)
    for local in (b, c):
        dispatch.execute_job(local)
    data = freeze(a["month"], a["version"], a["snapshot"])
    rows = schedule(data, (a["strategy"],)).candidates[0].rows
    return store, a, json.loads(json.dumps([asdict(r) for r in rows], default=str))


def due(store, job):
    change(store, job, "check_after=now()-interval '1 second'")
    assert remote.probe(job["task_id"])


def test_accepted_but_timeout(external, monkeypatch):
    store, job, rows = external
    tid = job["task_id"]
    calls = []

    def send(self, request, *args, **kwargs):
        calls.append(request.method)
        key = request.headers["idempotency-key"]
        if len(calls) == 1:
            assert json.loads(request.content)["key"] == key
            raise httpx.ReadTimeout("accepted")
        assert request.url.path == "/jobs/" + key
        if len(calls) == 2:
            return httpx.Response(404, request=request)
        return httpx.Response(
            200,
            json={"key": "wrong" if len(calls) == 3 else key, "status": "succeeded", "rows": rows},
            request=request,
        )

    monkeypatch.setattr(httpx.Client, "send", send)
    dispatch.execute_job(job)
    dispatch.execute_job(job)
    for _ in range(2):
        due(store, job)
        jobs.sweep(tid)
        assert not jobs.claim("duplicate", tid) and not dispatch.merge_ready(tid)
        assert job_rows(store, tid)[0]["status"] == "unknown"
        assert store.load(tid).status == "running"
    due(store, job)
    assert calls == ["POST", "GET", "GET", "GET"]
    assert dispatch.merge_ready(tid) and not dispatch.merge_ready(tid)
    assert store.load(tid).revision == 3 and not store.load(tid).state.failed_strategies


def test_cancel_then_late_success(external, monkeypatch):
    store, job, rows = external
    tid = job["task_id"]
    item = remote.prepare(job)
    command(store, tid, "cancel")
    monkeypatch.setattr(
        remote,
        "exchange",
        lambda j, p: {"key": str(j["remote_key"]), "status": "succeeded", "rows": rows},
    )
    due(store, job)
    assert not remote.finish(item, {"key": str(item["remote_key"]), "status": "failed"})
    assert not dispatch.merge_ready(tid)
    assert store.load(tid).status == "cancelled"
    assert (
        store.conn.scalar(
            text("SELECT result FROM planning_job WHERE remote_key=:remote_key"), item
        )
        is None
    )
    assert (
        store.conn.scalar(
            text(
                "SELECT count(*) FROM audit_event WHERE trace_id=:t AND action='task.remote.late_succeeded'"
            ),
            {"t": tid},
        )
        == 1
    )


def test_only_definitive_negative_permits_retry(external, monkeypatch):
    store, job, _ = external
    old = remote.prepare(job)

    def exchange(j, p):
        assert p is None
        return {
            "key": str(j["remote_key"]),
            "status": "pending" if j["check_count"] <= 5 else "not_executed",
        }

    monkeypatch.setattr(remote, "exchange", exchange)
    for _ in range(5):
        due(store, job)
    assert job_rows(store, job["task_id"])[0]["attention"]
    due(store, job)
    change(store, job, "available_at=now()")
    new = jobs.claim("replacement", job["task_id"])
    assert new["attempt"] == 2
    assert remote.prepare(new)["remote_key"] != old["remote_key"]


def test_malformed_and_stale(external):
    store, job, _ = external
    item = remote.prepare(job)
    assert remote.finish(
        item, {"key": str(item["remote_key"]), "status": "succeeded", "rows": [{"quantity": True}]}
    )
    assert not remote.finish(item, {})
    assert job_rows(store, job["task_id"])[0]["status"] == "unknown"
    assert not jobs.settle(job, "[]")
