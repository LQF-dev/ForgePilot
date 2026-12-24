"""Only fixed identifiers enter SQL. User data is always parameterized."""

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.inputs.schemas import Calendar, Kind, Record

TABLES = {
    "demand": "production_demand",
    "capacity": "production_capacity",
    "calendar": "working_calendar",
    "priority": "product_priority",
}


def scope(conn: Connection, user: str, month: str) -> dict[str, Any]:
    try:
        first = date.fromisoformat(month + "-01")
        if first.isoformat()[:7] != month:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "请选择有效月份，格式为 YYYY-MM") from None
    space = conn.execute(
        text("SELECT workspace_id FROM chat_user WHERE id=:user"), {"user": user}
    ).scalar_one()
    return {"workspace_id": space, "month": first}


def read_rows(conn: Connection, params: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    table = TABLES[kind]
    order = "work_date" if kind == "calendar" else "code"
    rows = conn.execute(
        text(f"""SELECT * FROM {table}
             WHERE workspace_id=:workspace_id AND month=:month ORDER BY {order}"""),
        params,
    )
    return [{k: v for k, v in row.items() if k != "workspace_id"} for row in rows.mappings()]


def snapshot(conn: Connection, params: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {kind: read_rows(conn, params, kind) for kind in TABLES}


def mutate(
    conn: Connection,
    params: dict[str, Any],
    kind: Kind,
    data: Record | None = None,
    row_id: UUID | None = None,
    revision: int | None = None,
) -> dict[str, Any]:
    table = TABLES[kind]
    if data and data.kind != kind:
        raise HTTPException(422, "数据类型与页面不一致")
    if isinstance(data, Calendar) and data.work_date.replace(day=1) != params["month"]:
        raise HTTPException(422, "日期必须在所选月份内")
    fields = data.model_dump(exclude={"kind"}) if data else {}
    args = {**params, **fields}
    if row_id is None:
        columns = ", ".join(args)
        values = ", ".join(":" + key for key in args)
        query = f"INSERT INTO {table} ({columns}) VALUES ({values})"
    else:
        args.update(id=row_id, revision=revision)
        where = "WHERE workspace_id=:workspace_id AND month=:month AND id=:id"
        current = conn.scalar(text(f"SELECT revision FROM {table} {where} FOR UPDATE"), args)
        if current is None:
            raise HTTPException(404, "记录不存在或已被删除，请刷新")
        if current != revision:
            raise HTTPException(409, "该记录已变更，请刷新后重新编辑")
        if data:
            assignments = ", ".join(f"{key}=:{key}" for key in fields)
            query = f"UPDATE {table} SET {assignments},revision=revision+1,updated_at=now() {where}"
        else:
            query = f"DELETE FROM {table} {where}"
    try:
        row = conn.execute(text(query + " RETURNING id,revision"), args).mappings().one()
        return dict(row)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(409, "这个月已有相同编号或日期，请编辑已有记录") from None
        raise
