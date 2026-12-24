"""Tool events must represent actual execution without leaking failed input."""

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text

from app.db import engine
from app.tools.executor import execute


def events(turn: UUID) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return list(
            conn.scalars(
                text("SELECT payload FROM turn_event WHERE turn_id=:t ORDER BY seq"), {"t": turn}
            )
        )


def test_pair_repeated_queries(turn: UUID) -> None:
    results = execute(
        turn, [("query_production_demand", {"month": "2027-01", "product": p}) for p in ["a", "Z"]]
    )
    a, b, ra, rb = events(turn)
    assert a["id"] == ra["id"] != b["id"] == rb["id"]
    assert a["args"]["product"] == "A"
    assert ra["result"] == results[0] and ra["result"]["total_units"] == 473
    assert rb["result"] == results[1] and rb["result"]["matched"] == 0
    assert ra["batch_ms"] == rb["batch_ms"] >= 0


def test_no_raw_args(turn: UUID) -> None:
    with pytest.raises(ValueError):
        execute(
            turn, [("query_production_capacity", {"month": "2027-01", "extra": "PRIVATE_MARKER"})]
        )
    (rejected,) = events(turn)
    assert "PRIVATE_MARKER" not in str(rejected)
    assert "args" not in rejected and rejected["result"]["error"]


def test_failed_and_cancelled(turn: UUID) -> None:
    calls = [("query_working_calendar", {"month": "2027-02", "day": 30})]
    with pytest.raises(ValueError):
        execute(turn, calls)
    start, fail = events(turn)
    assert start["id"] == fail["id"] and fail["result"]["error"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE chat_turn SET status='cancelled' WHERE id=:id"), {"id": turn})
    with pytest.raises(ValueError):
        execute(turn, calls)
    assert events(turn) == [start, fail]
