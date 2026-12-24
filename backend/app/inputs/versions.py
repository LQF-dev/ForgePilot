import json
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.inputs.schemas import Kind, Record
from app.inputs.service import mutate, snapshot


def lock_space(conn: Connection, params: dict[str, Any]) -> None:
    conn.execute(
        text("SELECT id FROM workspace WHERE id=:workspace_id FOR UPDATE"), params
    ).scalar_one()


def current(conn: Connection, params: dict[str, Any]) -> int:
    return int(
        conn.execute(
            text("""SELECT coalesce(max(version),1) FROM input_version
        WHERE workspace_id=:workspace_id AND month=:month"""),
            params,
        ).scalar_one()
    )


def read_version(conn: Connection, params: dict[str, Any], version: int) -> dict[str, Any]:
    """Use a repeatable-read transaction. v1 is materialized on the first change."""
    result = conn.scalar(
        text("""SELECT snapshot FROM input_version
      WHERE workspace_id=:workspace_id AND month=:month AND version=:version"""),
        {**params, "version": version},
    )
    if result is None and version == 1 and current(conn, params) == 1:
        return snapshot(conn, params)
    if result is None:
        raise HTTPException(404, "版本不存在")
    return dict(result)


def capture(
    conn: Connection,
    params: dict[str, Any],
    version: int,
    source: str,
    actor: str | None = None,
    draft: UUID | None = None,
) -> None:
    conn.execute(
        text("""INSERT INTO input_version(workspace_id,month,version,source,actor_id,draft_id,snapshot)
        VALUES(:workspace_id,:month,:version,:source,:actor,:draft,cast(:snapshot as jsonb))"""),
        {
            **params,
            "version": version,
            "source": source,
            "actor": actor,
            "draft": draft,
            "snapshot": json.dumps(jsonable_encoder(snapshot(conn, params)), ensure_ascii=False),
        },
    )


def baseline(conn: Connection, params: dict[str, Any]) -> int:
    version = current(conn, params)
    if version == 1:
        capture(conn, params, 1, "initial")
    return version


def manual(
    conn: Connection,
    params: dict[str, Any],
    user: str,
    kind: Kind,
    data: Record | None = None,
    row_id: UUID | None = None,
    revision: int | None = None,
) -> dict[str, Any]:
    lock_space(conn, params)
    version = baseline(conn, params)
    result = mutate(conn, params, kind, data, row_id, revision)
    capture(conn, params, version + 1, "manual", user)
    from app.audit import record

    op = "create" if row_id is None else ("update" if data else "delete")
    record(
        conn,
        user,
        "input." + op,
        result["id"],
        kind=kind,
        month=params["month"],
        version=version + 1,
        base_version=version,
        revision=result["revision"],
    )
    return {**result, "version": version + 1}
