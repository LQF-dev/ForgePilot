"""Report enqueue/retry, progress and downloads share the planning task's access boundary."""

from fastapi import HTTPException
from sqlalchemy import text

from app.planning.machine import Rejected
from app.planning.models import Task
from app.planning.store import Doc, Store, encode
from app.worker_health import require_worker

from .analysis import Provider
from .export import Format
from .models import PlanRef, PreviewRequest, Reference
from .sources import build


def enqueue(
    store: Store, task: Task, fmt: Format | None, provider: Provider, baseline: Reference | None
) -> None:
    op = task.state.pending
    assert op and op.kind == "export" and task.state.plan_id
    params = {"t": task.id, "op": op.operation_id, "rev": task.revision}
    if op.attempt == 1:
        snapshot = build(
            store, PreviewRequest(target=PlanRef(plan_id=task.state.plan_id), baseline=baseline)
        )
        store.conn.execute(
            text("""INSERT INTO report_run(id,task_id,task_revision,operation_id,snapshot,provider)
            VALUES(:op,:t,:rev,:op,cast(:snapshot as jsonb),:provider)"""),
            {**params, "snapshot": encode(snapshot), "provider": provider},
        )
        add_steps(store, op.operation_id, fmt)
        return
    rid = store.conn.scalar(
        text("""UPDATE report_run SET task_revision=:rev,operation_id=:op
        WHERE task_id=:t AND operation_id IS NOT NULL RETURNING id"""),
        params,
    )
    if not rid:
        raise Rejected("报告任务不存在")
    requeue(store, rid, fmt)


def add_steps(store: Store, rid: str, fmt: Format | None) -> None:
    require_worker(store.conn)
    steps = ["analysis", "xlsx", "pdf"] if fmt in (None, "both") else ["analysis", fmt]
    store.conn.execute(
        text("INSERT INTO report_job(report_id,step) VALUES(:rid,:step)"),
        [{"rid": rid, "step": s} for s in steps],
    )


def requeue(store: Store, rid: str, fmt: Format | None) -> None:
    require_worker(store.conn)
    changed = store.conn.execute(
        text("""UPDATE report_job SET status='queued',attempt=0,available_at=now(),
        started_at=NULL,heartbeat_at=NULL,finished_at=NULL,error=NULL,owner=NULL
        WHERE report_id=:rid AND status='failed' AND (:fmt='both' OR step=:fmt)"""),
        {"rid": rid, "fmt": fmt or "both"},
    )
    if not changed.rowcount or store.conn.scalar(
        text("""SELECT 1 FROM report_job
        WHERE report_id=:rid AND step='analysis' AND status='failed'"""),
        {"rid": rid},
    ):
        raise Rejected("只能重试失败的文件，摘要失败时请重试整个失败部分")


def progress(store: Store, tid: str, rid: str | None = None) -> list[Doc]:
    rows = store.conn.execute(
        text("""SELECT r.id AS report_id,r.task_revision,r.operation_id,
        j.step,j.status,j.attempt,j.total_attempts,j.error,j.heartbeat_at,
        j.started_at,j.finished_at,j.lease_until,
        (j.status='running' AND j.heartbeat_at < now()-interval '30 seconds') AS stale_heartbeat,
        octet_length(j.content) AS size,
        j.analysis->>'mode' AS analysis_mode,
        CASE WHEN j.status='retry' THEN j.available_at END AS retry_at
        FROM report_run r JOIN report_job j ON j.report_id=r.id
        JOIN planning_task t ON t.id=r.task_id
        WHERE t.id=:t AND t.user_id=:u AND t.workspace_id=:w AND ((:rid='' AND r.operation_id IS NOT NULL) OR r.id=:rid)
        ORDER BY CASE j.step WHEN 'analysis' THEN 1 WHEN 'xlsx' THEN 2 ELSE 3 END"""),
        {"t": tid, "u": store.user, "w": store.space, "rid": rid or ""},
    ).mappings()
    return [dict(row) for row in rows]


def download(store: Store, rid: str, fmt: str) -> bytes:
    row = store.conn.execute(
        text("""SELECT j.status,j.content FROM report_run r
        JOIN planning_task t ON t.id=r.task_id JOIN report_job j ON j.report_id=r.id
        WHERE r.id=:rid AND j.step=:fmt AND t.user_id=:u AND t.workspace_id=:w"""),
        {"rid": rid, "fmt": fmt, "u": store.user, "w": store.space},
    ).first()
    if not row:
        raise HTTPException(404, "报告文件不存在")
    if row.status != "succeeded":
        raise Rejected("该文件尚未生成成功")
    return bytes(row.content)
