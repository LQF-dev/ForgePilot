"""Model adapters are mocked only at the HTTP boundary. Tools read real PostgreSQL."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text

from app.db import engine
from app.providers import ENDPOINTS, stream
from app.tools.demo import extract
from app.tools.executor import execute
from app.tools.registry import REGISTRY


def test_parameter_extraction() -> None:
    assert extract("2027年1月产品A的需求") == [
        ("query_production_demand", {"month": "2027-01", "product": "A"})
    ]
    assert extract("2027-01-04开工吗")[0][1]["day"] == 4
    assert extract("2027年1月L1日产能")[0][1] == {"month": "2027-01", "line": "L1"}
    assert extract("2027年1月", "查产品B的优先级")[0][1]["product"] == "B"
    assert extract("产品B呢", "2027年1月产品A的需求")[0][1]["product"] == "B"
    assert len(extract("查询2027年1月的四类基础数据")) == 4
    with pytest.raises(ValueError):
        extract("生产需求")


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("delete", {"month": "2027-01"}),
        ("query_production_demand", {"month": "2027-13"}),
        ("query_production_demand", {"month": "2027-01", "workspace_id": "demo"}),
        ("query_working_calendar", {"month": "2027-01", "day": True}),
        ("query_production_capacity", {"month": "2027-01", "line": "; DROP TABLE x"}),
    ],
)
def test_invalid(name: str, args: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        execute(uuid4(), [(name, args)])


def test_workspace_results(turn: UUID) -> None:
    demand, capacity, calendar, priority = execute(
        turn, [(name, {"month": "2027-01"}) for name in REGISTRY]
    )
    assert demand["total_units"] == 973
    assert capacity["daily_units"] == 350
    assert calendar["working"] == [4, 5]
    assert priority["items"][1]["priority"] == "高"
    assert not execute(turn, [("query_product_priority", {"month": "2027-02"})])[0]["matched"]
    with pytest.raises(ValueError):
        execute(turn, [("query_working_calendar", {"month": "2027-02", "day": 30})])
    with engine.begin() as conn:
        conn.execute(text("UPDATE chat_turn SET status='cancelled' WHERE id=:i"), {"i": turn})
    with pytest.raises(ValueError):
        execute(turn, [("query_production_demand", {"month": "2027-01"})])


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_real_tool_roundtrip(turn: UUID, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    prefix = "FORGEPILOT_" + name.upper()
    monkeypatch.setenv(prefix + "_KEY", "fake")
    monkeypatch.setenv(prefix + "_MODEL", "fixture")
    claude = name == "anthropic"
    seen = 0

    @contextmanager
    def simulate(method: str, url: str, **kw: Any) -> Iterator[httpx.Response]:
        nonlocal seen
        seen += 1
        body = kw["json"]
        assert len(body["tools"]) == len(REGISTRY) == 4
        frames: list[dict[str, Any]] = []
        function = "query_production_demand"
        if seen == 1:
            pieces = ['{"month":"2027-', '01","product":"A"}']
            if claude:
                frames.append(
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {
                            "type": "tool_use",
                            "id": "call1",
                            "name": function,
                            "input": {},
                        },
                    }
                )
                for piece in pieces:
                    frames.append(
                        {
                            "type": "content_block_delta",
                            "index": 0,
                            "delta": {"type": "input_json_delta", "partial_json": piece},
                        }
                    )
            else:
                for index, piece in enumerate(pieces):
                    call: dict[str, Any] = {"index": 0, "function": {"arguments": piece}}
                    if index == 0:
                        call.update(id="call1")
                        call["function"]["name"] = function
                    frames.append({"choices": [{"delta": {"tool_calls": [call]}}]})
        else:
            final = body["messages"][-1]
            result = final["content"][0] if claude else final
            assert result["tool_use_id" if claude else "tool_call_id"] == "call1"
            payload = json.loads(result["content"])
            assert payload["total_units"] == 473 and "workspace_id" not in result["content"]
            if claude:
                frames.append(
                    {
                        "type": "content_block_delta",
                        "delta": {"type": "text_delta", "text": "473件"},
                    }
                )
            else:
                frames.append({"choices": [{"delta": {"content": "473件"}}]})
        if claude:
            frames.append({"type": "message_stop"})
        raw = "".join("data: " + json.dumps(event) + "\n\n" for event in frames)
        if not claude:
            raw += "data: [DONE]\n\n"
        yield httpx.Response(200, text=raw, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "stream", simulate)
    assert (
        "".join(
            stream(
                name,
                "fixture",
                [{"role": "user", "content": "请用一句话概括2027年1月产品A需求"}],
                {},
                turn,
            )
        )
        == "473件"
    )
    assert seen == 2
