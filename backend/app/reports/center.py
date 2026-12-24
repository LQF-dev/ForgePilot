"""Read the owner's archived exports without rerunning a solver, model or renderer."""

from typing import Literal

from fastapi import HTTPException
from pydantic import TypeAdapter
from sqlalchemy import text

from app.planning.store import Doc, Store

from .analysis import Analysis, AnalyzedReport
from .document import assemble
from .jobs import progress
from .models import ReportData

type Filter = Literal["running", "completed", "failed", "partial"]
REPORT = TypeAdapter(ReportData)
SUMMARY = TypeAdapter(Analysis)

# Each retry reuses the same run. The formal plan version, not the retry revision,
# identifies the business version shown in the archive.
INDEX = """SELECT r.id,r.task_id,r.created_at,t.revision,t.status,
    CASE WHEN t.state->'last_error'->>'code'='REPORT_PARTIAL' THEN 'partial'
         ELSE t.status END AS outcome,
    to_char(p.month,'YYYY-MM') AS month,p.version,p.current_plan,
    r.snapshot->>'kind' AS kind,
    (SELECT array_agg(j.step ORDER BY j.step DESC) FROM report_job j
        WHERE j.report_id=r.id AND j.step<>'analysis') AS formats
    FROM report_run r JOIN planning_task t ON t.id=r.task_id
    JOIN production_plan p ON p.task_id=t.id AND p.workspace_id=t.workspace_id
    WHERE r.operation_id IS NOT NULL AND t.user_id=:u AND t.workspace_id=:w"""


def archive(store: Store, month: str | None, status: Filter | None, offset: int, limit: int) -> Doc:
    params = {
        "u": store.user,
        "w": store.space,
        "month": month,
        "status": status,
        "offset": offset,
        "limit": limit,
    }
    base = INDEX + (" AND to_char(p.month,'YYYY-MM')=:month" if month else "")
    condition = " WHERE outcome=:status" if status else ""
    rows = store.conn.execute(
        text(
            "SELECT * FROM ("
            + base
            + ") items"
            + condition
            + " ORDER BY created_at DESC,id LIMIT :limit OFFSET :offset"
        ),
        params,
    ).mappings()
    counts = dict(
        store.conn.execute(
            text("SELECT outcome,count(*) FROM (" + base + ") items GROUP BY outcome"), params
        )
        .tuples()
        .all()
    )
    return {
        "items": [dict(row) for row in rows],
        "counts": counts,
        "total": counts.get(status, 0) if status else sum(counts.values()),
    }


def detail(store: Store, rid: str) -> Doc:
    params = {"u": store.user, "w": store.space, "rid": rid}
    item = store.conn.execute(text(INDEX + " AND r.id=:rid"), params).mappings().first()
    if not item:
        raise HTTPException(404, "报告不存在或无权读取")
    row = store.conn.execute(
        text("""SELECT r.snapshot,j.analysis FROM report_run r
        JOIN report_job j ON j.report_id=r.id AND j.step='analysis' WHERE r.id=:rid"""),
        params,
    ).one()
    report = REPORT.validate_python(row.snapshot)
    analysis = SUMMARY.validate_python(row.analysis) if row.analysis else None
    tables = assemble(AnalyzedReport(report, analysis)).tables if analysis else []
    history = store.conn.execute(
        text("""SELECT revision,action,created_at,
        snapshot->'task'->'state'->'last_error'->>'code' AS error
        FROM planning_history WHERE task_id=:tid AND action IN
        ('confirm','export','retry_export','export_failed','report_ready') ORDER BY revision DESC"""),
        {"tid": item["task_id"]},
    ).mappings()
    versions = store.conn.execute(
        text("""SELECT r.id,p.version,p.current_plan,r.created_at,t.status
        FROM report_run r JOIN planning_task t ON t.id=r.task_id
        JOIN production_plan p ON p.task_id=t.id AND p.workspace_id=t.workspace_id
        WHERE r.operation_id IS NOT NULL AND t.user_id=:u AND t.workspace_id=:w AND p.month=cast(:month as date)
        ORDER BY p.version DESC"""),
        {**params, "month": item["month"] + "-01"},
    ).mappings()
    return {
        **item,
        "source": report.target.source,
        "summary": report.target.indicators.summary,
        "baseline": report.baseline.source if report.baseline else None,
        "delta": report.delta.summary if report.delta else None,
        "analysis": analysis,
        "tables": tables,
        "steps": progress(store, item["task_id"]),
        "history": [dict(h) for h in history],
        "versions": [dict(v) for v in versions],
    }
