"""Short transactions only. PostgreSQL owns the clock and fences stale writers."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.db import engine, verify_target

from .store import Doc


@contextmanager
def transaction() -> Iterator[Connection]:
    with engine.begin() as conn:
        verify_target(conn)
        yield conn


def claim(owner: str, task_id: str | None = None) -> Doc | None:
    restriction = " AND j.task_id=:task" if task_id else ""
    with transaction() as conn:
        row = (
            conn.execute(
                text(
                    """WITH pick AS (
            SELECT j.operation_id,j.strategy,i.snapshot,i.version,t.state->>'month' AS month
            FROM planning_job j JOIN planning_task t ON t.id=j.task_id AND t.revision=j.task_revision
            JOIN planning_input i ON i.workspace_id=t.workspace_id AND i.id=t.state->>'input_id'
            WHERE j.status IN ('queued','retry') AND j.available_at<=now()
            AND j.created_at>now()-interval '30 minutes' AND j.attempt<4
            AND t.status='running' AND t.state->'pending'->>'operation_id'=j.operation_id
            """
                    + restriction
                    + """
            ORDER BY j.available_at,j.operation_id,j.ordinal LIMIT 1 FOR UPDATE OF j SKIP LOCKED)
            UPDATE planning_job j SET status='running',attempt=attempt+1,owner=:owner,
              lease_token=gen_random_uuid(),lease_until=now()+interval '60 seconds',
              started_at=now(),heartbeat_at=now()
            FROM pick p WHERE j.operation_id=p.operation_id AND j.strategy=p.strategy
            RETURNING j.*,p.snapshot,p.version,p.month"""
                ),
                {"owner": owner, "task": task_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None


FENCE = """ WHERE task_id=:task_id AND task_revision=:task_revision AND operation_id=:operation_id
    AND generation=:generation AND strategy=:strategy AND attempt=:attempt
    AND status='running' AND lease_token=:lease_token AND lease_until>clock_timestamp()
    AND started_at>clock_timestamp()-interval '5 minutes'
    AND created_at>clock_timestamp()-interval '30 minutes'"""


def renew(job: Doc) -> bool:
    with transaction() as conn:
        return (
            conn.execute(
                text(
                    """UPDATE planning_job SET heartbeat_at=clock_timestamp(),
            lease_until=clock_timestamp()+interval '60 seconds'"""
                    + FENCE
                ),
                job,
            ).rowcount
            == 1
        )


# The same backoff applies to a crashed solver and a lost worker.
RETRY_SQL = """UPDATE planning_job SET lease_token=NULL,lease_until=NULL,error=:reason,
    status=CASE WHEN :transient AND attempt<4 AND created_at>now()-interval '30 minutes'
        THEN 'retry' ELSE 'failed' END,
    available_at=now()+CASE attempt WHEN 1 THEN interval '2 seconds'
        WHEN 2 THEN interval '10 seconds' ELSE interval '30 seconds' END,
    finished_at=CASE WHEN :transient AND attempt<4 AND created_at>now()-interval '30 minutes'
        THEN NULL ELSE now() END"""


def attempt_event(conn: Connection, row: Doc) -> None:
    from app.audit import record

    user = conn.scalar(text("SELECT user_id FROM planning_task WHERE id=:t"), {"t": row["task_id"]})
    if user:
        record(
            conn,
            user,
            "strategy.attempt",
            row["operation_id"],
            trace=row["task_id"],
            origin="worker",
            outcome="success" if row["status"] == "succeeded" else "failed",
            strategy=row["strategy"],
            attempt=row["attempt"],
            status=row["status"],
            owner=row["owner"],
            error_code=row["error"],
            started_ms=int(row["started_at"].timestamp() * 1000) if row["started_at"] else None,
        )


def settle(
    job: Doc, result: str | None = None, *, error: str = "SOLVER_ERROR", transient: bool = True
) -> bool:
    sql = (
        RETRY_SQL
        if result is None
        else """UPDATE planning_job SET status='succeeded',
        lease_token=NULL,lease_until=NULL,error=NULL,result=cast(:rows as jsonb),finished_at=now()"""
    )
    with transaction() as conn:
        row = (
            conn.execute(
                text(sql + FENCE + " RETURNING *"),
                {**job, "rows": result, "reason": error, "transient": transient},
            )
            .mappings()
            .first()
        )
        if row:
            attempt_event(conn, dict(row))
        return bool(row)


def sweep(task_id: str | None = None) -> None:
    with transaction() as conn:
        restriction = " AND task_id=:task" if task_id else ""
        for reason, condition in [
            (
                "DEADLINE",
                "status IN ('queued','retry','running') AND created_at<=now()-interval '30 minutes'",
            ),
            ("NO_PROGRESS", "status='running' AND started_at<=now()-interval '5 minutes'"),
            ("LEASE_EXPIRED", "status='running' AND lease_until<=now()"),
        ]:
            rows = (
                conn.execute(
                    text(RETRY_SQL + " WHERE " + condition + restriction + " RETURNING *"),
                    {"task": task_id, "transient": reason != "DEADLINE", "reason": reason},
                )
                .mappings()
                .all()
            )
            for row in rows:
                attempt_event(conn, dict(row))
