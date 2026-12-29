"""Per-call timings. No prompts, responses, URL parameters or credentials in telemetry."""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.audit import record
from app.db import engine

_target: ContextVar[tuple[str, str] | None] = ContextVar("model_target", default=None)


@contextmanager
def target(kind: str, ref: object) -> Iterator[None]:
    token = _target.set((kind, str(ref)))
    try:
        yield
    finally:
        _target.reset(token)


@contextmanager
def model_call(provider: str, model: str, scope: str, usage: dict[str, int]) -> Iterator[None]:
    owner = _target.get()
    started = time.time_ns() // 1000000
    clock = time.perf_counter()
    outcome = "failed"
    try:
        yield
        outcome = "success"
    finally:
        if owner:
            kind, ref = owner
            query = {
                "chat": "SELECT c.owner_id FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id WHERE t.id=:r",
                "report": "SELECT t.user_id FROM report_run r JOIN planning_task t ON t.id=r.task_id WHERE r.id=:r",
                "user": "SELECT id FROM chat_user WHERE id=:r",
            }[kind]
            elapsed = round((time.perf_counter() - clock) * 1000)
            try:
                with engine.begin() as conn:
                    conn.exec_driver_sql("SET LOCAL statement_timeout='800ms'")
                    uid = conn.scalar(text(query), {"r": ref})
                    if uid:
                        record(
                            conn,
                            uid,
                            "model.call",
                            ref,
                            origin="worker",
                            outcome=outcome,
                            trace=ref,
                            provider=provider,
                            model=model,
                            kind=scope,
                            started_ms=started,
                            elapsed_ms=elapsed,
                            tokens=usage.get("total"),
                            input_tokens=usage.get("input"),
                            output_tokens=usage.get("output"),
                        )
            except SQLAlchemyError:
                logging.getLogger(__name__).warning("Model timing unavailable")
