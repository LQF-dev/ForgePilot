"""The browser writes commands and reads durable events, never the model stream."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection
from starlette.concurrency import run_in_threadpool

from app import forms, supervisor
from app.auth import identify
from app.db import engine, verify_target
from app.events import emit
from app.inputs.drafts import cards
from app.inputs.schemas import Record
from app.navigation import Receipt, intent, receive
from app.pages import PAGES, PageContext, context_reply, resolve
from app.planning.assistant import Anchor
from app.planning.decisions import Choice, decide
from app.providers import models
from app.turn_timeout import expire_turns
from app.worker_health import require_worker

router = APIRouter(prefix="/api/v1")
ACTIVE = ("queued", "streaming")


class Title(BaseModel):
    title: str = Field(min_length=1, max_length=80, pattern=r"\S")


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    provider: str = "demo"
    schedule_ref: Anchor | None = None
    page_context: PageContext | None = None


class Rating(BaseModel):
    feedback: Literal[1, -1]


def owned(conn: Connection, request: Request, cid: UUID, lock: bool = False) -> None:
    query = "SELECT id FROM conversation WHERE owner_id=:u AND id=:c"
    if not conn.scalar(
        text(query + (" FOR UPDATE" if lock else "")), {"u": identify(conn, request), "c": cid}
    ):
        raise HTTPException(404, "会话不存在")


def turn_status(conn: Connection, request: Request, tid: UUID, lock: bool = False) -> str:
    query = """SELECT t.status FROM chat_turn t JOIN conversation c ON t.conversation_id=c.id
             WHERE t.id=:t AND c.owner_id=:u"""
    status = conn.scalar(
        text(query + (" FOR UPDATE OF t" if lock else "")), {"u": identify(conn, request), "t": tid}
    )
    if not status:
        raise HTTPException(404, "消息不存在")
    return str(status)


@router.get("/me")
def me(request: Request) -> dict[str, Any]:
    with engine.connect() as conn:
        identify(conn, request)
        return {**request.state.profile, "models": models(), "pages": PAGES}


@router.get("/conversations")
def conversations(request: Request, q: str = "") -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("""SELECT id,title,updated_at FROM conversation c WHERE owner_id=:u
          AND (:q='' OR title ILIKE :pattern OR EXISTS (
          SELECT FROM chat_turn WHERE conversation_id=c.id AND (question ILIKE :pattern OR answer ILIKE :pattern)))
          ORDER BY updated_at DESC"""),
            {"u": identify(conn, request), "q": q, "pattern": f"%{q[:80]}%"},
        )
        return [dict(r) for r in rows.mappings()]


@router.post("/conversations")
def create(request: Request, data: Title) -> dict[str, UUID]:
    cid = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO conversation(id,owner_id,title) VALUES (:c,:u,:title)"),
            {"c": cid, "u": identify(conn, request), "title": data.title.strip()},
        )
    return {"id": cid}


@router.patch("/conversations/{cid}")
def rename(request: Request, cid: UUID, data: Title) -> None:
    with engine.begin() as conn:
        owned(conn, request, cid, True)
        conn.execute(
            text("UPDATE conversation SET title=:title WHERE id=:c"),
            {"c": cid, "title": data.title.strip()},
        )


@router.delete("/conversations/{cid}")
def delete(request: Request, cid: UUID) -> None:
    with engine.begin() as conn:
        owned(conn, request, cid, True)
        conn.execute(text("DELETE FROM conversation WHERE id=:c"), {"c": cid})


@router.get("/conversations/{cid}/turns")
def history(request: Request, cid: UUID) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        owned(conn, request, cid)
        rows = conn.execute(
            text("""SELECT id,question,answer,status,seq,model,provider,error,created_at,first_ms,tokens,feedback,schedule,report,page_context - 'row_id' AS page_context,
          (SELECT payload FROM turn_event p WHERE p.turn_id=t.id AND p.kind='plan.state' ORDER BY p.seq DESC LIMIT 1) AS plan,
          (SELECT payload FROM turn_event p WHERE p.turn_id=t.id AND p.seq=t.seq AND p.kind='page.action' AND t.status='streaming' AND t.updated_at>=now()-interval '30 seconds') AS pending_action,
          coalesce((SELECT jsonb_agg(e.payload ORDER BY e.seq)
            FROM turn_event e WHERE e.turn_id=t.id AND e.kind IN ('tool.start','tool.result')),
            '[]'::jsonb) AS tool_events
          FROM chat_turn t WHERE conversation_id=:c ORDER BY created_at,id"""),
            {"c": cid},
        )
        turns = rows.mappings().all()
        drafts = cards(conn, [r["id"] for r in turns if r["status"] == "completed"])
        return [{**r, "draft": drafts.get(r["id"])} for r in turns]


@router.post("/conversations/{cid}/turns", status_code=202)
def submit(
    request: Request, cid: UUID, data: Question, idempotency_key: Annotated[UUID, Header()]
) -> dict[str, UUID]:
    with engine.begin() as conn:
        owned(conn, request, cid, True)
        params = {"c": cid, "k": idempotency_key}
        old = conn.execute(
            text(
                "SELECT id,question,provider,page_context,schedule_ref FROM chat_turn WHERE conversation_id=:c AND request_key=:k"
            ),
            params,
        ).first()
        if old:
            saved = (
                PageContext.model_validate(
                    {k: old.page_context[k] for k in PageContext.model_fields}
                )
                if old.page_context
                else None
            )
            if (
                (old.schedule_ref or {}).get("explicit")
                != (data.schedule_ref.model_dump() if data.schedule_ref else None)
                or saved != data.page_context
                or (old.question, old.provider)
                != (
                    data.question,
                    data.provider,
                )
            ):
                raise HTTPException(409, "请求标识已用于其他内容")
            request.state.resource = str(old.id)
            return {"id": old.id}
        if conn.scalar(
            text(
                "SELECT 1 FROM chat_turn WHERE conversation_id=:c AND status IN ('queued','streaming')"
            ),
            params,
        ):
            raise HTTPException(409, "当前会话仍在生成")
        model = models().get(data.provider)
        if not model:
            raise HTTPException(422, "模型未配置")
        context = (
            resolve(conn, identify(conn, request), data.page_context) if data.page_context else None
        )
        if context and not intent(data.question) and context_reply(data.question, context):
            model = "页面状态 · 本地"
        require_worker(conn)
        tid = uuid4()
        request.state.resource = str(tid)
        anchor = None
        if data.schedule_ref:
            anchor = {**data.schedule_ref.model_dump(), "explicit": data.schedule_ref.model_dump()}
        else:
            recent = (
                conn.execute(
                    text("""SELECT p.id,p.revision FROM chat_turn t JOIN planning_task p
                ON p.id=t.schedule->>'task_id' JOIN conversation c ON c.id=t.conversation_id AND c.owner_id=p.user_id
                WHERE t.conversation_id=:c AND t.status='completed' ORDER BY t.created_at DESC LIMIT 1"""),
                    params,
                )
                .mappings()
                .first()
            )
            if recent:
                anchor = dict(recent)
        conn.execute(
            text("""INSERT INTO chat_turn(id,conversation_id,request_key,question,provider,model,status,page_context,schedule_ref)
         VALUES(:t,:c,:k,:q,:p,:m,'queued',CAST(:ctx AS jsonb),CAST(:ref AS jsonb))"""),
            {
                **params,
                "t": tid,
                "q": data.question,
                "p": data.provider,
                "m": model,
                "ctx": json.dumps(context) if context else None,
                "ref": json.dumps(anchor) if anchor else None,
            },
        )
        conn.execute(text("UPDATE conversation SET updated_at=now() WHERE id=:c"), params)
        emit(conn, tid, "status", {"status": "queued"})
    return {"id": tid}


@router.post("/turns/{tid}/page-actions/{action_id}/result")
def page_result(
    request: Request,
    tid: UUID,
    action_id: UUID,
    data: Receipt,
    idempotency_key: Annotated[UUID, Header()],
) -> dict[str, bool]:
    with engine.begin() as conn:
        turn_status(conn, request, tid, True)
        receive(conn, tid, idempotency_key, action_id, data)
    return {"received": True}


@router.post("/turns/{tid}/page-actions/{action_id}/draft")
def form_draft(request: Request, tid: UUID, action_id: UUID, data: Record) -> dict[str, Any]:
    with engine.begin() as conn:
        verify_target(conn)
        if turn_status(conn, request, tid, True) != "completed":
            raise HTTPException(409, "请等待页面操作完成后再核对")
        return forms.review(conn, identify(conn, request), tid, action_id, data)


@router.post("/turns/{tid}/schedule")
def schedule_decision(request: Request, tid: UUID, data: Choice) -> dict[str, Any]:
    return decide(request, tid, data)


@router.post("/turns/{tid}/cancel")
def cancel(request: Request, tid: UUID) -> None:
    with engine.begin() as conn:
        if turn_status(conn, request, tid, True) in ACTIVE:
            conn.execute(text("UPDATE chat_turn SET status='cancelled' WHERE id=:t"), {"t": tid})
            if state := supervisor.latest(conn, tid):
                supervisor.stop(state, "已停止执行。")
                supervisor.publish(conn, tid, state)
            emit(conn, tid, "turn.done", {"status": "cancelled"})


@router.post("/turns/{tid}/feedback")
def feedback(request: Request, tid: UUID, data: Rating) -> None:
    with engine.begin() as conn:
        if turn_status(conn, request, tid, True) != "completed":
            raise HTTPException(409, "仅完整回答可评价")
        conn.execute(
            text("UPDATE chat_turn SET feedback=:v WHERE id=:t"), {"t": tid, "v": data.feedback}
        )


def batch(
    request: Request, tid: UUID, after: int, check_timeout: bool = False
) -> tuple[str, list[str]]:
    with engine.begin() as conn:
        status = turn_status(conn, request, tid)
        if check_timeout and status in ACTIVE and expire_turns(conn, tid):
            status = "failed"
        rows = conn.execute(
            text(
                """SELECT e.seq,e.kind,
                  CASE WHEN e.kind='page.action' AND NOT EXISTS (
                    SELECT 1 FROM chat_turn t WHERE t.id=e.turn_id AND t.status='streaming'
                    AND t.seq=e.seq AND t.updated_at>=now()-interval '30 seconds'
                  ) THEN 'null'::jsonb ELSE e.payload END AS payload
                FROM turn_event e WHERE e.turn_id=:t AND e.seq>:n ORDER BY e.seq LIMIT 100"""
            ),
            {"t": tid, "n": after},
        )
        frames = [
            f"id: {r.seq}\nevent: {r.kind}\ndata: {json.dumps(r.payload, ensure_ascii=False)}\n\n"
            for r in rows
        ]
        return status, frames


@router.get("/turns/{tid}/events")
async def events(
    request: Request, tid: UUID, after: int = 0, last_event_id: int = Header(0)
) -> StreamingResponse:
    cursor = max(0, after, last_event_id)
    first = await run_in_threadpool(batch, request, tid, cursor, True)

    async def deliver() -> AsyncIterator[str]:
        status, frames = first
        next_check = time.monotonic() + 10
        pos = cursor
        idle = 0
        while True:
            for frame in frames:
                yield frame
                pos += 1
            if status not in ACTIVE and len(frames) < 100:
                return
            if not frames:
                idle += 1
                if idle % 50 == 0:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(0.2)
            try:
                check = time.monotonic() >= next_check
                status, frames = await run_in_threadpool(batch, request, tid, pos, check)
                if check:
                    next_check = time.monotonic() + 10
            except HTTPException:
                yield "event: revoked\ndata: {}\n\n"
                return

    return StreamingResponse(
        deliver(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
