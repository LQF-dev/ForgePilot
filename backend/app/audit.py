"""Workspace-scoped events. Never persist request bodies, prompts or provider responses."""

import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.db import engine, verify_target

router = APIRouter(prefix="/api/v1/audit")
FIELDS = {
    "started_ms",
    "elapsed_ms",
    "model",
    "input_tokens",
    "output_tokens",
    "operation_id",
    "strategy",
    "error_code",
    "owner",
    "month",
    "kind",
    "version",
    "base_version",
    "revision",
    "roles",
    "enabled",
    "previous_roles",
    "previous_enabled",
    "format",
    "http_status",
    "method",
    "matched",
    "count",
    "tool",
    "call_id",
    "step",
    "attempt",
    "stage",
    "status",
    "provider",
    "tokens",
    "fields",
    "draft_id",
    "task_id",
}


def record(
    conn: Connection,
    actor: UUID | str,
    action: str,
    resource: object,
    *,
    origin: str = "user",
    outcome: str = "success",
    trace: object = None,
    **details: Any,
) -> None:
    conn.execute(
        text("""INSERT INTO audit_event(workspace_id,actor_id,origin,action,outcome,resource,trace_id,details)
        SELECT workspace_id,id,:origin,:action,:result,:target,:trace,cast(:info as jsonb) FROM chat_user WHERE id=:uid"""),
        {
            "uid": actor,
            "origin": origin,
            "action": action,
            "result": outcome,
            "target": str(resource),
            "trace": str(trace or uuid4()),
            "info": json.dumps(
                {k: v for k, v in details.items() if k in FIELDS and v is not None}, default=str
            ),
        },
    )


def tool(conn: Connection, tid: UUID, kind: str, payload: dict[str, Any]) -> None:
    uid = conn.scalar(
        text(
            """SELECT c.owner_id FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id WHERE t.id=:t"""
        ),
        {"t": tid},
    )
    result = payload.get("result", {})
    status = "pending" if kind == "tool.start" else "success"
    if result.get("error"):
        status = "denied" if "无权" in str(result["error"]) else "failed"
    record(
        conn,
        uid,
        kind,
        tid,
        trace=tid,
        origin="agent",
        outcome=status,
        call_id=payload.get("id"),
        tool=payload.get("name"),
        matched=result.get("matched"),
        count=result.get("count"),
        fields=sorted(payload.get("args", {})),
    )


def denied_tool(tid: UUID, name: str) -> None:
    with engine.begin() as conn:
        verify_target(conn)
        uid = conn.scalar(
            text(
                """SELECT c.owner_id FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id WHERE t.id=:id"""
            ),
            {"id": tid},
        )
        if uid:
            record(
                conn,
                uid,
                "tool.blocked",
                tid,
                trace=tid,
                origin="agent",
                outcome="denied",
                tool=name,
            )


def response_event(request: Request, status: int) -> None:
    profile = getattr(request.state, "profile", None)
    if not profile:
        return
    route = request.scope["route"].path
    target = route
    if status >= 400:
        action = "request.rejected"
        result = {403: "denied", 409: "conflict"}.get(status, "failed")
    elif route in (
        "/api/v1/reports/export",
        "/api/v1/reports/analyze",
        "/api/v1/reports/{rid}/files/{fmt}",
    ):
        action = "report." + ("download" if "files" in route else route.split("/")[-1])
        result = "success"
        target = request.path_params.get("rid", route)
    else:
        return
    with engine.begin() as conn:
        verify_target(conn)
        record(
            conn,
            profile["id"],
            action,
            target,
            outcome=result,
            http_status=status,
            draft_id=request.path_params.get("draft_id"),
            task_id=request.path_params.get("tid")
            if route.startswith("/api/v1/tasks/")
            and len(str(request.path_params.get("tid"))) == 32
            and all(c in "0123456789abcdef" for c in str(request.path_params.get("tid")))
            else None,
            method=request.method,
            format=request.path_params.get("fmt"),
            trace=request.state.trace,
        )


@router.get("")
def search(
    request: Request,
    actor: UUID | None = None,
    outcome: Literal["pending", "success", "denied", "failed", "conflict"] | None = None,
    category: Literal[
        "auth", "member", "chat", "tool", "draft", "input", "task", "report", "request"
    ]
    | None = None,
    ref: str = Query("", max_length=160),
    since: datetime | None = None,
    until: datetime | None = None,
    before: int = Query(9223372036854775807, gt=0, le=9223372036854775807),
    limit: int = Query(30, ge=1, le=100),
) -> dict[str, Any]:
    from app.auth import identify

    with engine.begin() as conn:
        verify_target(conn)
        identify(conn, request)
        sql = """SELECT a.id::text AS id,a.occurred_at,a.actor_id,u.username,a.origin,a.action,a.outcome,a.resource,a.trace_id,a.details
        FROM audit_event a LEFT JOIN chat_user u ON u.id=a.actor_id AND u.workspace_id=a.workspace_id
        WHERE a.workspace_id=:w AND a.id<:before"""
        args: dict[str, Any] = {
            "w": request.state.profile["workspace_id"],
            "before": before,
            "n": limit + 1,
        }
        for key, value, condition in [
            ("actor", actor, "a.actor_id=:actor"),
            ("outcome", outcome, "a.outcome=:outcome"),
            ("category", category, "split_part(a.action,'.',1)=:category"),
            (
                "ref",
                ref,
                "(a.trace_id=:ref OR a.resource=:ref OR a.details->>'call_id'=:ref OR a.details->>'draft_id'=:ref OR a.details->>'task_id'=:ref)",
            ),
            ("since", since, "a.occurred_at>=:since"),
            ("until", until, "a.occurred_at<:until"),
        ]:
            if value:
                sql += " AND " + condition
                args[key] = value
        rows = conn.execute(text(sql + " ORDER BY a.id DESC LIMIT :n"), args).mappings().all()
        return {
            "items": [dict(r) for r in rows[:limit]],
            "next": rows[limit - 1]["id"] if len(rows) > limit else None,
        }
