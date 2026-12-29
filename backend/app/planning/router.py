import asyncio
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.reports.jobs import progress as report_steps

from .service import Decision, Start, execute, restore, session
from .store import Doc, Store, encode

router = APIRouter(prefix="/api/v1/tasks", tags=["排程任务"])
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


@router.post("")
def create(request: Request, body: Start, key: Key) -> Doc:
    return execute(request, key, body)


@router.get("")
def tasks(request: Request, conversation_id: UUID | None = None) -> list[Doc]:
    with session(request) as store:
        sql = """SELECT id,stage,status,revision,updated_at,state->>'month' AS month,parent_id,parent_revision
            FROM planning_task t WHERE user_id=:u AND workspace_id=:w"""
        if conversation_id:
            sql += " AND EXISTS(SELECT 1 FROM planning_conversation WHERE task_id=t.id AND conversation_id=:c)"
        return [
            dict(r)
            for r in store.conn.execute(
                text(sql + " ORDER BY updated_at DESC,id"),
                {"u": store.user, "w": store.space, "c": conversation_id},
            ).mappings()
        ]


@router.get("/{tid}")
def read(
    request: Request,
    tid: str,
    revision: int | None = Query(default=None, gt=0, le=9223372036854775807),
) -> Doc:
    with session(request) as store:
        return restore(store, tid, revision)


@router.get("/{tid}/jobs")
def progress(request: Request, tid: str) -> list[Doc]:
    with session(request) as store:
        task_head(store, tid)
        return job_rows(store, tid)


@router.post("/{tid}/checks/{key}")
def request_check(request: Request, tid: str, key: UUID) -> dict[str, bool]:
    from app.audit import record

    with session(request, write=True) as store:
        task_head(store, tid)
        changed = store.conn.scalar(
            text("""UPDATE planning_job SET check_after=clock_timestamp()
            WHERE task_id=:t AND remote_key=:key AND check_after IS NOT NULL AND check_token IS NULL
            AND (check_count>=5 OR remote_state='unknown') AND check_after>clock_timestamp()+interval '1 second'
            RETURNING strategy"""),
            {"t": tid, "key": key},
        )
        if not changed:
            raise HTTPException(409, "核查已在执行或已结束，请刷新")
        record(store.conn, store.user, "task.remote.check", key, trace=tid, kind=changed)
        return {"queued": True}


def job_rows(store: Store, tid: str) -> list[Doc]:
    if steps := report_steps(store, tid):
        return steps
    return [
        dict(row)
        for row in store.conn.execute(
            text("""
            SELECT task_revision,generation,operation_id,strategy,status,attempt,error,
                remote_key,remote_state,check_count,check_after,
                (check_after IS NOT NULL AND check_count>=5) AS attention,
                created_at,started_at,heartbeat_at,lease_until,finished_at,
                (status='running' AND heartbeat_at < now()-interval '30 seconds') AS stale_heartbeat,
                CASE WHEN status='retry' THEN available_at END AS retry_at
            FROM planning_job WHERE task_id=:t AND task_revision=(
                SELECT max(task_revision) FROM planning_job WHERE task_id=:t)
            ORDER BY ordinal"""),
            {"t": tid},
        ).mappings()
    ]


def task_head(store: Store, tid: str) -> Doc:
    row = (
        store.conn.execute(
            text("""SELECT revision,status FROM planning_task
        WHERE id=:t AND user_id=:u AND workspace_id=:w"""),
            {"t": tid, "u": store.user, "w": store.space},
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "排程任务不存在")
    return dict(row)


def batch(request: Request, tid: str, cursor: int) -> tuple[Doc, list[int]]:
    # Each read ends before sleeping or sending anything over the network.
    with session(request) as store:
        head = task_head(store, tid)
        seqs = list(
            store.conn.scalars(
                text("""SELECT seq FROM planning_outbox
            WHERE task_id=:t AND seq>:pos ORDER BY seq LIMIT 100"""),
                {"t": tid, "pos": cursor},
            )
        )
        return {**head, "jobs": job_rows(store, tid)}, seqs


@router.get("/{tid}/events")
async def events(
    request: Request,
    tid: str,
    after: int = Query(0, ge=0, le=9223372036854775807),
    last_event_id: int = Header(0, ge=0, le=9223372036854775807),
) -> StreamingResponse:
    cursor = max(after, last_event_id)
    first = await run_in_threadpool(batch, request, tid, cursor)

    async def deliver() -> AsyncIterator[str]:
        pos = cursor
        snapshot, seqs = first
        previous = ""
        idle = 0
        while True:
            for seq in seqs:
                yield f"id: {seq}\nevent: revision\ndata: {seq}\n\n"
                pos = seq
            # Always include the authoritative head, even for a stale or future cursor.
            frame = encode(snapshot)
            if frame != previous:
                yield f"event: progress\ndata: {frame}\n\n"
                previous = frame
            elif idle % 20 == 0:
                yield ": heartbeat\n\n"
            if snapshot["status"] != "running" or pos != snapshot["revision"]:
                return
            idle += 1
            await asyncio.sleep(0.5)
            try:
                snapshot, seqs = await run_in_threadpool(batch, request, tid, pos)
            except HTTPException:
                yield "event: revoked\ndata: {}\n\n"
                return

    return StreamingResponse(
        deliver(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/{tid}/history")
def history(request: Request, tid: str) -> list[Doc]:
    with session(request) as store:
        store.load(tid)
        return [
            dict(r)
            for r in store.conn.execute(
                text("""SELECT revision,action,actor,created_at,
            snapshot->'task'->>'stage' AS stage,snapshot->'task'->>'status' AS status
            FROM planning_history WHERE task_id=:t ORDER BY revision"""),
                {"t": tid},
            ).mappings()
        ]


@router.post("/{tid}/resume")
def advance(request: Request, tid: str, body: Decision, key: Key) -> Doc:
    return execute(request, key, body, tid)
