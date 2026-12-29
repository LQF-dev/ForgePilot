"""Chat and scheduling worker with independent liveness and lease renewal."""

import logging
import time
from threading import Thread
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.db import engine, verify_target
from app.generation import run_one
from app.navigation import expire_actions
from app.planning.dispatch import work
from app.planning.remote import monitor
from app.reports.worker import work as report_work
from app.worker_health import OFFLINE_SECONDS


def mark_alive(conn: Connection) -> None:
    # Lock before reading the previous timestamp so a recovery is recorded once.
    gap = conn.exec_driver_sql("""SELECT extract(epoch FROM clock_timestamp()-seen_at)
        FROM worker_heartbeat WHERE name='default' FOR UPDATE""").scalar_one_or_none()
    conn.exec_driver_sql("""INSERT INTO worker_heartbeat (name) VALUES ('default')
           ON CONFLICT (name) DO UPDATE SET seen_at=clock_timestamp()""")
    if gap is None or gap < OFFLINE_SECONDS:
        return
    # A heartbeat gap says nothing about the outcome of a job. Preserve the
    # evidence on active resources without changing leases or task revisions.
    logging.getLogger(__name__).warning("Worker heartbeat resumed after %.1fs", gap)
    try:
        with conn.begin_nested():
            conn.execute(
                text("""WITH affected AS (
                SELECT t.workspace_id,t.user_id,t.id,'task.worker_resumed' AS action
                FROM planning_task t WHERE t.status='running'
                AND EXISTS (SELECT FROM planning_job j WHERE j.task_id=t.id
                    AND j.status IN ('queued','running','retry','unknown'))
                UNION ALL
                SELECT t.workspace_id,t.user_id,r.id,'report.worker_resumed'
                FROM report_run r JOIN planning_task t ON t.id=r.task_id
                WHERE EXISTS (SELECT FROM report_job j WHERE j.report_id=r.id
                    AND j.status IN ('queued','running','retry'))
            )
            INSERT INTO audit_event(workspace_id,actor_id,origin,action,outcome,resource,trace_id,details)
            SELECT workspace_id,user_id,'system',action,'success',id,id,
                   jsonb_build_object('elapsed_ms',cast(:gap AS bigint)) FROM affected"""),
                {"gap": int(gap * 1000)},
            )
    except SQLAlchemyError:
        logging.getLogger(__name__).exception("Unable to record heartbeat gap")


def heartbeat() -> None:
    with engine.begin() as conn:
        verify_target(conn)
        mark_alive(conn)


def pulse() -> None:
    from app.monitoring import prune

    next_cleanup = 0.0
    while True:
        time.sleep(5)
        try:
            heartbeat()
        except SQLAlchemyError:
            logging.getLogger(__name__).warning("Heartbeat unavailable, retrying")
            continue
        try:
            with engine.begin() as conn:
                verify_target(conn)
                expire_actions(conn)
            if time.monotonic() >= next_cleanup:
                next_cleanup = time.monotonic() + 300
                prune()
        except Exception:
            logging.getLogger(__name__).exception("Worker maintenance failed")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Record the gap before the coordinator reclaims expired jobs.
    heartbeat()
    worker_id = uuid4().hex
    Thread(target=monitor, daemon=True).start()
    Thread(target=work, daemon=True).start()
    for slot in range(3):
        Thread(target=work, args=(f"{worker_id}/{slot}",), daemon=True).start()
    Thread(target=report_work, daemon=True).start()
    for slot in range(2):
        Thread(target=report_work, args=(f"{worker_id}/report/{slot}",), daemon=True).start()
    Thread(target=pulse, daemon=True).start()
    while True:
        try:
            if not run_one():
                time.sleep(0.5)
        except (SQLAlchemyError, RuntimeError, ValueError, KeyError, HTTPException) as exc:
            logging.getLogger(__name__).error("Worker failure: %s", type(exc).__name__)
            time.sleep(3)
