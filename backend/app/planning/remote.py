"""A committed submission intent can only be recovered with a read-only lookup."""

import json
import logging
import os
import time
from urllib.parse import urlsplit

import httpx
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.audit import record

from . import jobs
from .machine import Rejected
from .store import Doc

log = logging.getLogger(__name__)


def endpoint() -> str | None:
    raw = os.getenv("FORGEPILOT_SOLVER_URL", "").strip().rstrip("/")
    if not raw:
        return None
    try:
        u = urlsplit(raw)
        if (
            not u.hostname
            or u.username is not None
            or u.query
            or u.fragment
            or "\\" in raw
            or not (
                u.scheme == "https"
                or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1"))
            )
        ):
            raise ValueError
        httpx.URL(raw)
    except (ValueError, httpx.InvalidURL) as exc:
        raise Rejected("外部排程地址配置无效") from exc
    return raw


def exchange(job: Doc, payload: Doc | None) -> Doc:
    key = str(job["remote_key"])
    try:
        if job["remote_url"] != endpoint():
            return {}
        headers = {"Idempotency-Key": key}
        if token := os.getenv("FORGEPILOT_SOLVER_TOKEN"):
            headers["Authorization"] = "Bearer " + token
        url = job["remote_url"] + "/jobs"
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as client:
            response = (
                client.post(url, json={**payload, "key": key}, headers=headers)
                if payload is not None
                else client.get(url + "/" + key, headers=headers)
            )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict) and data.get("key") == key:
            return data
    except (httpx.HTTPError, ValueError, Rejected, RecursionError):
        pass
    return {}


def journal(conn: Connection, job: Doc, state: str, outcome: str) -> None:
    owner = conn.scalar(text("SELECT user_id FROM planning_task WHERE id=:task_id"), job)
    record(
        conn,
        owner,
        "task.remote." + state,
        job["remote_key"],
        origin="worker",
        trace=job["task_id"],
        outcome=outcome,
        kind=job["strategy"],
        attempt=job["attempt"],
        count=job["check_count"],
    )


def prepare(job: Doc) -> Doc | None:
    # Drop the solver lease before sending. Even a process kill cannot requeue a sent request.
    with jobs.transaction() as conn:
        row = (
            conn.execute(
                text(
                    """UPDATE planning_job SET status='unknown',remote_state='submitting',
            lease_token=NULL,lease_until=NULL,remote_key=gen_random_uuid(),check_token=gen_random_uuid(),
            check_count=0,check_after=clock_timestamp()+interval '30 seconds' """
                    + jobs.FENCE
                    + " AND remote_url IS NOT NULL RETURNING *"
                ),
                job,
            )
            .mappings()
            .first()
        )
        if not row:
            return None
        item = dict(row)
        journal(conn, item, "submitting", "pending")
        return item


def submit(job: Doc) -> None:
    item = prepare(job)
    if item:
        payload = {k: job[k] for k in ("month", "version", "snapshot", "strategy")}
        finish(item, exchange(item, payload))


def finish(job: Doc, data: Doc) -> bool:
    state = data.get("status")
    if data.get("key") != str(job["remote_key"]) or state not in (
        "succeeded",
        "not_executed",
        "failed",
        "pending",
    ):
        state = "unknown"
    rows = data.get("rows")
    if state == "succeeded" and (
        not isinstance(rows, list)
        or any(
            not isinstance(r, dict)
            or set(r) != {"day", "line", "product", "quantity"}
            or type(r["quantity"]) is not int
            or not all(
                isinstance(r[k], str) and len(r[k]) <= 64 and "\x00" not in r[k]
                for k in ("day", "line", "product")
            )
            for r in rows
        )
    ):
        state = "unknown"
    with jobs.transaction() as conn:
        current = (
            conn.execute(
                text("""SELECT * FROM planning_job WHERE remote_key=:remote_key
            AND check_token=:check_token AND check_after IS NOT NULL FOR UPDATE"""),
                job,
            )
            .mappings()
            .first()
        )
        if not current:
            return False
        cancelled = current["status"] == "cancelled"
        count = current["check_count"]
        params = {**current, "state": state}
        if state in ("unknown", "pending"):
            delay = (2, 10, 30, 60, 120)[min(count, 4)] if count < 5 else 300
            if count == 5:
                log.warning(
                    "Remote result unresolved task=%s strategy=%s", job["task_id"], job["strategy"]
                )
                journal(conn, params, "attention", "pending")
            conn.execute(
                text("""UPDATE planning_job SET remote_state=:state,check_token=NULL,
                check_after=clock_timestamp()+make_interval(secs=>:delay) WHERE remote_key=:remote_key"""),
                {**params, "delay": delay},
            )
            if count <= 5 or current["remote_state"] != state:
                journal(conn, params, state, "pending")
            return True
        retry = state == "not_executed" and current["attempt"] < 4 and not cancelled
        status = (
            "cancelled"
            if cancelled
            else "retry"
            if retry
            else "succeeded"
            if state == "succeeded"
            else "failed"
        )
        conn.execute(
            text("""UPDATE planning_job SET remote_state=:state,check_after=NULL,check_token=NULL,
            status=:new_status,result=cast(:rows as jsonb),error=:reason,
            available_at=now()+interval '2 seconds',finished_at=CASE WHEN :new_status='retry' THEN NULL ELSE now() END
            WHERE remote_key=:remote_key"""),
            {
                **params,
                "new_status": status,
                "rows": json.dumps(rows, allow_nan=False) if status == "succeeded" else None,
                "reason": "REMOTE_" + state.upper() if status in ("failed", "retry") else None,
            },
        )
        journal(
            conn,
            params,
            ("late_" if cancelled else "") + state,
            "success" if state == "succeeded" else "failed",
        )
        return True


def probe(task_id: str | None = None) -> bool:
    with jobs.transaction() as conn:
        row = (
            conn.execute(
                text("""WITH due AS (SELECT remote_key FROM planning_job
            WHERE check_after<=clock_timestamp() AND (:task='' OR task_id=:task)
            ORDER BY check_after LIMIT 1 FOR UPDATE SKIP LOCKED)
            UPDATE planning_job j SET check_token=gen_random_uuid(),check_count=check_count+1,
            check_after=clock_timestamp()+interval '30 seconds' FROM due
            WHERE j.remote_key=due.remote_key RETURNING j.*"""),
                {"task": task_id or ""},
            )
            .mappings()
            .first()
        )
        if not row:
            return False
        job = dict(row)
    finish(job, exchange(job, None))
    return True


def monitor() -> None:
    while True:
        try:
            if not probe():
                time.sleep(1)
        except Exception as exc:  # noqa: BLE001 - isolate each polling cycle
            log.error("Remote lookup interrupted: %s", type(exc).__name__)
            time.sleep(3)
