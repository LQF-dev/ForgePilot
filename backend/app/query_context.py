"""Project a read-only query from the preceding turn's durable tool events."""

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import text

from app.db import engine, verify_target
from app.tools.registry import REGISTRY, Code, Month


@dataclass(frozen=True)
class Query:
    kind: str
    args: dict[str, Any]

    def call(self) -> tuple[str, dict[str, Any]]:
        return next(n for n, tool in REGISTRY.items() if tool.kind == self.kind), self.args


class ProductChoice(Month):
    kind: Literal["demand", "priority"]
    products: list[Code] = Field(min_length=2, max_length=8)
    pending: bool = False


def previous_query(tid: UUID) -> Query | ProductChoice | None:
    # Limit BEFORE filtering. A later failed turn, page action or change of topic
    # must never cause an older successful query to become current again.
    with engine.connect() as conn:
        verify_target(conn)
        rows = conn.execute(
            text("""
            SELECT s.payload->'query_choice' AS choice, s.payload->>'name' AS name, s.payload->'args' AS args,
                   r.payload->'result'->>'matched' AS matched,
                   r.payload->>'comparison_base' AS comparison_base
            FROM chat_turn t
            JOIN LATERAL (
                SELECT id,status,updated_at,page_context,schedule,report FROM chat_turn
                WHERE conversation_id=t.conversation_id AND created_at<t.created_at
                ORDER BY created_at DESC,id DESC LIMIT 1
            ) p ON true
            JOIN turn_event s ON s.turn_id=p.id AND (
                s.kind='tool.start' OR (s.kind='status' AND s.payload ? 'query_choice')
            )
            LEFT JOIN turn_event r ON r.turn_id=p.id AND r.kind='tool.result'
                AND r.payload->>'id'=s.payload->>'id'
            WHERE t.id=:tid AND t.status='streaming' AND p.status='completed'
              AND p.updated_at >= t.created_at - interval '30 minutes'
              AND p.schedule IS NULL AND p.report IS NULL
              AND p.page_context IS NOT DISTINCT FROM t.page_context
            ORDER BY s.seq
        """),
            {"tid": tid},
        ).all()
    if len(rows) == 1 and rows[0].choice:
        return ProductChoice.model_validate(rows[0].choice)
    if not rows or any(r.name not in REGISTRY or not r.matched or int(r.matched) < 1 for r in rows):
        return None
    tool = REGISTRY[rows[0].name]
    if len(rows) > 1 and not (len(rows) == 2 and rows[1].comparison_base == "true"):
        # Only a single metric and month can be inherited. Never combine mixed tool calls.
        if tool.kind not in ("demand", "priority") or any(
            r.name != rows[0].name
            or r.args.get("month") != rows[0].args["month"]
            or not r.args.get("product")
            for r in rows
        ):
            return None
        products = list(dict.fromkeys(r.args["product"] for r in rows))
        if len(products) > 8:
            return None
        if len(products) > 1:
            return ProductChoice(month=rows[0].args["month"], kind=tool.kind, products=products)
    args = tool.schema.model_validate(rows[0].args).model_dump(exclude_none=True)
    return Query(tool.kind, args)
