"""Only the conversational fallback needs prior question/answer pairs."""

import os
from uuid import UUID

from sqlalchemy import text

from app.db import engine, verify_target


def _budget(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def load_messages(tid: UUID, question: str, *, previous_only: bool = False) -> list[dict[str, str]]:
    messages = [{"role": "user", "content": question}]
    limit = 1 if previous_only else _budget("FORGEPILOT_CHAT_HISTORY_MAX_TURNS", 10)
    remaining = _budget("FORGEPILOT_CHAT_HISTORY_MAX_CHARS", 16000) - len(question)
    if limit <= 0 or remaining <= 0:
        return messages
    with engine.connect() as conn:
        verify_target(conn)
        rows = conn.execute(
            text("""
            SELECT prev.question, prev.answer FROM chat_turn t
            JOIN chat_turn prev ON prev.conversation_id=t.conversation_id
            WHERE t.id=:tid AND prev.status='completed' AND prev.created_at<t.created_at
            ORDER BY prev.created_at DESC, prev.id DESC LIMIT :n
        """),
            {"tid": tid, "n": limit},
        )
        for row in rows:
            remaining -= len(row.question) + len(row.answer)
            if remaining < 0:
                break
            messages[:0] = [
                {"role": "user", "content": row.question},
                {"role": "assistant", "content": row.answer},
            ]
    return messages
