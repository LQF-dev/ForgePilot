from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request

from app.auth import identify
from app.db import engine, verify_target
from app.inputs.schemas import Kind, Record
from app.inputs.service import scope, snapshot
from app.inputs.versions import manual

router = APIRouter(prefix="/api/v1/inputs", tags=["生产基础数据"])
Revision = Annotated[int, Query(ge=1)]


@router.get("/{month}")
def read_inputs(month: str, request: Request) -> dict[str, list[dict[str, Any]]]:
    with engine.begin() as conn:
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        verify_target(conn)
        return snapshot(conn, scope(conn, identify(conn, request), month))


@router.post("/{month}", status_code=201)
def create(month: str, request: Request, data: Record) -> dict[str, Any]:
    with engine.begin() as conn:
        verify_target(conn)
        user = identify(conn, request)
        return manual(conn, scope(conn, user, month), user, data.kind, data)


@router.put("/{month}/{kind}/{row_id}")
def update(
    month: str, kind: Kind, row_id: UUID, revision: Revision, request: Request, data: Record
) -> dict[str, Any]:
    with engine.begin() as conn:
        verify_target(conn)
        user = identify(conn, request)
        return manual(conn, scope(conn, user, month), user, kind, data, row_id, revision)


@router.delete("/{month}/{kind}/{row_id}")
def delete(
    month: str, kind: Kind, row_id: UUID, revision: Revision, request: Request
) -> dict[str, Any]:
    with engine.begin() as conn:
        verify_target(conn)
        user = identify(conn, request)
        return manual(conn, scope(conn, user, month), user, kind, None, row_id, revision)
