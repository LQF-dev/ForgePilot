"""Database-backed report steps. Rendering and model calls run outside transactions."""

import logging
import time
from threading import Event, Thread
from typing import Literal, cast

from pydantic import TypeAdapter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.planning.jobs import transaction
from app.planning.store import Doc, Store, encode

from .analysis import Analysis, AnalyzedReport, analyze
from .export import render
from .models import ReportData
from .pdf import FontUnavailable

REPORT = TypeAdapter(ReportData)
SUMMARY = TypeAdapter(Analysis)
LOG = logging.getLogger(__name__)
ACTIVE = """t.status='running' AND t.revision=r.task_revision AND t.stage='plan_confirmed'
    AND t.state->'pending'->>'operation_id'=r.operation_id"""
FENCE = """ WHERE report_id=:report_id AND step=:step AND status='running'
    AND lease_token=:lease_token AND lease_until>clock_timestamp()
    AND started_at>clock_timestamp()-interval '5 minutes'"""
FAILED = """UPDATE report_job SET lease_token=NULL,lease_until=NULL,error=:code,
    status=CASE WHEN attempt>=3 THEN 'failed' ELSE 'retry' END,
    available_at=now()+CASE WHEN attempt=1 THEN interval '2 seconds' ELSE interval '10 seconds' END,
    finished_at=CASE WHEN attempt>=3 THEN now() END"""


def claim(owner: str, tid: str | None = None) -> Doc | None:
    with transaction() as conn:
        restriction = " AND t.id=:tid" if tid else ""
        row = (
            conn.execute(
                text(
                    """WITH pick AS (
            SELECT j.step,j.report_id,r.snapshot,r.provider,a.analysis FROM report_run r
            JOIN planning_task t ON t.id=r.task_id JOIN report_job j ON j.report_id=r.id
            JOIN report_job a ON a.report_id=r.id AND a.step='analysis'
            WHERE j.status IN ('queued','retry') AND j.available_at<=now()
            AND (j.step='analysis' OR a.status='succeeded') AND """
                    + "(r.operation_id IS NULL OR ("
                    + ACTIVE
                    + "))"
                    + restriction
                    + """
            ORDER BY j.available_at,r.id,j.step DESC LIMIT 1 FOR UPDATE OF j SKIP LOCKED)
            UPDATE report_job j SET status='running',attempt=attempt+1,total_attempts=total_attempts+1,
            owner=:owner,started_at=now(),heartbeat_at=now(),lease_token=gen_random_uuid(),
            lease_until=now()+interval '60 seconds',error=NULL FROM pick p
            WHERE j.report_id=p.report_id AND j.step=p.step
            RETURNING j.report_id,j.step,j.lease_token,p.snapshot,p.provider,p.analysis"""
                ),
                {"owner": owner, "tid": tid},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None


def renew(job: Doc) -> bool:
    with transaction() as conn:
        return (
            conn.execute(
                text(
                    """UPDATE report_job SET heartbeat_at=clock_timestamp(),
            lease_until=clock_timestamp()+interval '60 seconds'"""
                    + FENCE
                ),
                job,
            ).rowcount
            == 1
        )


def settle(job: Doc, result: Analysis | bytes | None = None, code: str = "RENDER_ERROR") -> bool:
    with transaction() as conn:
        if result is None:
            sql = FAILED
        else:
            sql = """UPDATE report_job SET status='succeeded',finished_at=now(),error=NULL,
                lease_token=NULL,lease_until=NULL,analysis=cast(:summary as jsonb),content=:content"""
        return (
            conn.execute(
                text(sql + FENCE),
                {
                    **job,
                    "code": code,
                    "summary": encode(result) if isinstance(result, Analysis) else None,
                    "content": result if isinstance(result, bytes) else None,
                },
            ).rowcount
            == 1
        )


def pulse(job: Doc, stop: Event) -> None:
    while not stop.wait(15):
        try:
            if not renew(job):
                return
        except SQLAlchemyError:
            LOG.warning("Report lease renewal unavailable")


def execute(job: Doc) -> bool:
    logging.getLogger(__name__).info(
        "trace_id=%s report_id=%s step=%s", job["report_id"], job["report_id"], job["step"]
    )
    stop = Event()
    thread = Thread(target=pulse, args=(job, stop), daemon=True)
    thread.start()
    try:
        result: Analysis | bytes
        try:
            report = REPORT.validate_python(job["snapshot"])
            if job["step"] == "analysis":
                from app.spans import target

                with target("report", job["report_id"]):
                    result = analyze(report, job["provider"]).analysis
            else:
                summary = SUMMARY.validate_python(job["analysis"])
                fmt = cast(Literal["xlsx", "pdf"], job["step"])
                result = render(AnalyzedReport(report, summary), fmt)[1]
        except FontUnavailable:
            return settle(job, code="FONT_UNAVAILABLE")
        except Exception as exc:  # noqa: BLE001 - isolate failed jobs and polling cycles
            LOG.error("Report step %s failed: %s", job["step"], type(exc).__name__)
            return settle(
                job, code="ANALYSIS_ERROR" if job["step"] == "analysis" else "RENDER_ERROR"
            )
        return settle(job, result)
    finally:
        stop.set()
        thread.join(timeout=1)


def recover(tid: str | None = None) -> None:
    with transaction() as conn:
        restriction = (
            " AND report_id IN (SELECT id FROM report_run WHERE task_id=:tid)" if tid else ""
        )
        conn.execute(
            text(
                FAILED
                + """ WHERE status='running' AND
            (lease_until<=now() OR started_at<=now()-interval '5 minutes')"""
                + restriction
            ),
            {"tid": tid, "code": "LEASE_EXPIRED"},
        )
        conn.execute(
            text(
                """UPDATE report_job j SET status='failed',error='ANALYSIS_FAILED',finished_at=now()
            WHERE j.status='queued' AND EXISTS(SELECT FROM report_job a WHERE a.report_id=j.report_id
            AND a.step='analysis' AND a.status='failed')"""
                + restriction
            ),
            {"tid": tid},
        )


def merge(tid: str | None = None) -> bool:
    with transaction() as conn:
        restriction = " AND t.id=:tid" if tid else ""
        row = conn.execute(
            text(
                """SELECT t.user_id,t.id,r.id AS rid,r.operation_id,r.task_revision
            FROM report_run r JOIN planning_task t ON t.id=r.task_id WHERE """
                + ACTIVE
                + restriction
                + """
            AND NOT EXISTS(SELECT FROM report_job j WHERE j.report_id=r.id AND j.status NOT IN ('failed','succeeded'))
            ORDER BY r.created_at LIMIT 1"""
            ),
            {"tid": tid},
        ).first()
        if not row:
            return False
        store = Store(conn, str(row.user_id), write=True)
        task = store.load(row.id, lock=True)
        op = task.state.pending
        if task.revision != row.task_revision or not op or op.operation_id != row.operation_id:
            return False
        steps = dict(
            conn.execute(
                text("SELECT step,status FROM report_job WHERE report_id=:rid"), {"rid": row.rid}
            )
            .tuples()
            .all()
        )
        if len(steps) < 2 or "analysis" not in steps:
            raise RuntimeError("Missing report steps")
        if "failed" in steps.values():
            partial = any(steps.get(f) == "succeeded" for f in ("xlsx", "pdf"))
            after = store.machine.operation_failed(
                task.id,
                task.revision,
                op.operation_id,
                "REPORT_PARTIAL" if partial else "REPORT_FAILED",
            )
            action = "export_failed"
        else:
            after = store.machine.report_ready(task.id, task.revision, op.operation_id, row.rid)
            action = "report_ready"
        store.save(after, action, actor="worker")
        return True


def work(owner: str | None = None) -> None:
    while True:
        try:
            if owner is None:
                recover()
                if merge():
                    continue
            elif job := claim(owner):
                execute(job)
                continue
            time.sleep(1)
        except Exception as exc:  # noqa: BLE001 - isolate failed jobs and polling cycles
            LOG.error("Report worker failure: %s", type(exc).__name__)
            time.sleep(3)
