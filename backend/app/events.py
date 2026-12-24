"""Ordered durable events shared by the API and worker."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection


def emit(conn: Connection, tid: UUID, kind: str, payload: dict[str, Any]) -> None:
    if kind in ("tool.start", "tool.result"):
        from app.audit import tool

        tool(conn, tid, kind, payload)
    conn.execute(
        text("""WITH updated AS (
        UPDATE chat_turn SET seq=seq+1,updated_at=now() WHERE id=:t RETURNING seq)
        INSERT INTO turn_event(turn_id,seq,kind,payload) SELECT :t,seq,:k,CAST(:p AS jsonb) FROM updated"""),
        {"t": tid, "k": kind, "p": json.dumps(payload, ensure_ascii=False)},
    )
