"""Tool calls can only propose. Explicit authenticated decisions apply stored changes."""

import json
from datetime import date
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, TypeAdapter
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import identify
from app.db import engine, verify_target
from app.inputs.schemas import Kind, Record
from app.inputs.service import TABLES, mutate, scope
from app.inputs.versions import baseline, capture, current, lock_space, read_version

router = APIRouter(prefix="/api/v1", tags=["变更草稿与版本"])
adapter: TypeAdapter[Record] = TypeAdapter(Record)
FIELDS = {
    "demand": ["quantity"],
    "capacity": ["daily_capacity", "products"],
    "calendar": ["is_working"],
    "priority": ["priority"],
}


def preview(
    conn: Connection, tid: UUID, params: dict[str, Any], items: list[tuple[Kind, dict[str, Any]]]
) -> dict[str, Any]:
    changes = []
    seen = set()
    for kind, args in items:
        key = "work_date" if kind == "calendar" else "code"
        target = (
            date.fromisoformat(args["work_date"])
            if kind == "calendar"
            else args["code"].strip().upper()
        )
        row = (
            conn.execute(
                text(f"""SELECT * FROM {TABLES[kind]} WHERE workspace_id=:workspace_id
            AND month=:month AND {key}=:target"""),
                {**params, "target": target},
            )
            .mappings()
            .first()
        )
        if not row:
            return {"error": f"未找到 {target} 的指定记录，请核对月份和编号。整批未生成草稿。"}
        if row["id"] in seen:
            return {"error": "同一条记录请合并为一次修改。"}
        seen.add(row["id"])
        old = {k: row[k] for k in FIELDS[kind]}
        expected = args.get("expected")
        if expected is not None and expected != old[FIELDS[kind][0]]:
            return {"error": f"{target} 的当前值与指定原值不符，请重新查询。"}
        new = {k: args.get(k, v) for k, v in old.items()}
        validated = adapter.validate_python({"kind": kind, key: str(target), **new}).model_dump()
        new = {k: validated[k] for k in old}
        if old == new:
            return {"error": f"{target} 没有变化，整批未生成草稿。"}
        changes.append(
            {
                "kind": kind,
                "target": str(target),
                "row_id": str(row["id"]),
                "revision": row["revision"],
                "before": old,
                "after": new,
            }
        )
    version = current(conn, params)
    conn.execute(
        text("""INSERT INTO input_draft(turn_id,workspace_id,month,base_version,changes)
        VALUES(:tid,:workspace_id,:month,:v,cast(:changes as jsonb))"""),
        {**params, "tid": tid, "v": version, "changes": json.dumps(changes)},
    )
    return {"pending": True, "count": len(changes), "base_version": version}


def card(conn: Connection, tid: UUID) -> dict[str, Any] | None:
    return cards(conn, [tid]).get(tid)


def cards(conn: Connection, turn_ids: list[UUID]) -> dict[UUID, dict[str, Any]]:
    if not turn_ids:
        return {}
    rows = conn.execute(
        text("""SELECT turn_id,id,month,base_version,changes,expires_at,applied_version,
        CASE WHEN status='pending' AND expires_at<=now() THEN 'expired'
             WHEN status='pending' AND base_version<>coalesce((SELECT max(version) FROM input_version v
              WHERE v.workspace_id=d.workspace_id AND v.month=d.month),1) THEN 'conflict'
             ELSE status END AS status
        FROM input_draft d WHERE turn_id=ANY(:ids)"""),
        {"ids": turn_ids},
    )
    return {
        row["turn_id"]: jsonable_encoder(dict(row), exclude={"turn_id"}) for row in rows.mappings()
    }


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["confirm", "cancel"]
    base_version: int


@router.post("/input-drafts/{draft_id}/decision")
def decide(request: Request, draft_id: UUID, data: Decision) -> dict[str, Any]:
    from app import supervisor

    with engine.begin() as conn:
        verify_target(conn)
        user = identify(conn, request)
        row = (
            conn.execute(
                text("""SELECT d.* FROM input_draft d JOIN chat_turn t ON t.id=d.turn_id
         JOIN conversation c ON c.id=t.conversation_id JOIN chat_user u ON c.owner_id=u.id
         WHERE d.id=:id AND u.id=:user AND u.workspace_id=d.workspace_id
         AND t.status='completed' AND t.schedule IS NULL FOR UPDATE OF d"""),
                {"id": draft_id, "user": user},
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "草稿不可用")
        if row["base_version"] != data.base_version:
            raise HTTPException(409, "草稿版本不匹配")
        target = "applied" if data.action == "confirm" else "cancelled"
        if row["status"] != "pending":
            if row["status"] != target:
                raise HTTPException(409, "草稿已经处理，请重新打开会话")
            prior = dict(card(conn, row["turn_id"]) or {})
            if plan := supervisor.latest(conn, row["turn_id"]):
                supervisor.attach_plan(conn, row["turn_id"], prior, plan)
            return prior
        params = {"workspace_id": row["workspace_id"], "month": row["month"]}
        lock_space(conn, params)
        version = None
        if conn.scalar(
            text("SELECT clock_timestamp()>=:deadline"), {"deadline": row["expires_at"]}
        ):
            target = "expired"
        elif current(conn, params) != data.base_version:
            target = "conflict"
        elif data.action == "confirm":
            # Keep a conflict receipt even when a later row rejects the whole batch.
            try:
                with conn.begin_nested():
                    apply_changes(conn, params, row["changes"], user, draft_id)
                version = data.base_version + 1
            except HTTPException as exc:
                if exc.status_code not in (404, 409):
                    raise
                target = "conflict"
        conn.execute(
            text("""UPDATE input_draft SET status=:status,applied_version=:v,decided_at=now()
                  WHERE id=:id"""),
            {"id": draft_id, "status": target, "v": version},
        )
        result = card(conn, row["turn_id"])
        if result and (plan := supervisor.decide(conn, row["turn_id"], target)):
            supervisor.attach_plan(conn, row["turn_id"], result, plan)
    if target in ("expired", "conflict"):
        raise HTTPException(
            410 if target == "expired" else 409, "草稿已过期或当月数据已变化，请重新发起修改"
        )
    return dict(result or {})


def apply_changes(
    conn: Connection,
    params: dict[str, Any],
    changes: list[dict[str, Any]],
    user: str,
    draft_id: UUID,
) -> None:
    version = baseline(conn, params)
    for item in changes:
        kind = item["kind"]
        key = "work_date" if kind == "calendar" else "code"
        record = adapter.validate_python({"kind": kind, key: item["target"], **item["after"]})
        mutate(conn, params, kind, record, UUID(item["row_id"]), item["revision"])
    capture(conn, params, version + 1, "assistant", user, draft_id)
    from app.audit import record as log_event

    turn = conn.scalar(text("SELECT turn_id FROM input_draft WHERE id=:id"), {"id": draft_id})
    for change in changes:
        log_event(
            conn,
            user,
            "input.apply",
            change["row_id"],
            trace=turn,
            draft_id=draft_id,
            kind=change["kind"],
            month=params["month"],
            base_version=version,
            version=version + 1,
            fields=sorted(change["after"]),
        )


@router.get("/input-versions/{month}")
def versions(request: Request, month: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        verify_target(conn)
        params = scope(conn, identify(conn, request), month)
        rows = conn.execute(
            text("""SELECT version,source,created_at FROM input_version
              WHERE workspace_id=:workspace_id AND month=:month ORDER BY version DESC"""),
            params,
        )
        return [dict(r) for r in rows.mappings()] or [
            {"version": 1, "source": "initial", "created_at": None}
        ]


@router.get("/input-versions/{month}/{version}")
def historical(request: Request, month: str, version: int) -> dict[str, Any]:
    with engine.begin() as conn:
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        verify_target(conn)
        params = scope(conn, identify(conn, request), month)
        return read_version(conn, params, version)
