"""Run serial plans on real isolated workspaces and acknowledge page actions via HTTP."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from test_navigation import login

from app import navigation as nav
from app import planner, supervisor
from app.db import engine
from app.providers import stream

Q = "先查询2027年1月L1的日产能，再打开生产能力页面，然后定位L1，最后预填日产能为250件，确认后再查询L1的日产能"


def submit(tid, q):
    api = login(tid)
    with pytest.raises(nav.AwaitPage):
        # Create a legacy pending plan directly. New turns never start serial plans.
        parts = planner.split(q)
        supervisor.start(
            tid, supervisor.compile_plan(parts, planner.offline(parts, None), None), {}
        )
    return api


def history(api, tid):
    return api.get(f"/api/v1/conversations/{tid}/turns").json()[0]


def statuses(item):
    return [s["status"] for s in item["plan"]["steps"]]


def pending(api, tid):
    action = history(api, tid)["pending_action"]
    return f"/api/v1/turns/{tid}/page-actions/{action['id']}"


def ack(api, tid, path, outcome="ok"):
    return api.post(
        path + "/result",
        json={"outcome": outcome, "count": 2},
        headers={"Idempotency-Key": str(tid)},
    )


@pytest.mark.parametrize("decision", ["confirm", "cancel"])
def test_confirm_then_read(turn, decision):
    api = submit(turn, Q)
    assert statuses(history(api, turn)) == ["done", "waiting", "pending", "pending", "pending"]
    first = pending(api, turn)
    assert ack(api, uuid4(), first).status_code == 409
    assert ack(api, turn, first).is_success
    second = pending(api, turn)
    assert first != second
    assert ack(api, turn, first).status_code == 409
    assert ack(api, turn, second).is_success
    third = pending(api, turn)
    assert ack(api, turn, third).is_success
    item = history(api, turn)
    assert item["status"] == "completed" and statuses(item) == ["done"] * 3 + ["confirm", "pending"]
    assert len(item["tool_events"]) == 8
    assert "200" in item["plan"]["steps"][0]["result"]
    draft = api.post(
        third + "/draft",
        json={"kind": "capacity", "code": "L1", "daily_capacity": 260, "products": ["A", "B"]},
    ).json()
    assert history(api, turn)["draft"]["id"] == draft["id"]
    for _ in range(2):
        reply = api.post(
            f"/api/v1/input-drafts/{draft['id']}/decision",
            json={"base_version": 1, "action": decision},
        ).json()
        result = history(api, turn)
        assert reply["plan"] == result["plan"]
        if decision == "confirm":
            assert statuses(result) == ["done"] * 5
            assert "260" in result["plan"]["steps"][-1]["result"]
            assert len(result["tool_events"]) == 10
        else:
            assert statuses(result)[-2:] == ["failed", "skipped"]
            assert len(result["tool_events"]) == 8
            assert api.get("/api/v1/inputs/2027-01").json()["capacity"][0]["daily_capacity"] == 200


@pytest.mark.parametrize("failure", ["timeout", "missing", "changed", "cancel"])
def test_abort(turn, failure):
    api = submit(turn, "打开产能页，定位 L1 并填 250")
    assert ack(api, turn, pending(api, turn)).is_success
    path = pending(api, turn)
    if failure == "timeout":
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE chat_turn SET updated_at=now()-interval '40 seconds' WHERE id=:id"),
                {"id": turn},
            )
            nav.expire_actions(conn)
            nav.expire_actions(conn)
    elif failure == "cancel":
        assert api.post(f"/api/v1/turns/{turn}/cancel").is_success
    else:
        assert ack(api, turn, path, failure).is_success
    assert ack(api, turn, path).status_code == 409
    item = history(api, turn)
    assert statuses(item) == ["done", "failed", "skipped"]
    assert not item["pending_action"] and not item["draft"]


def test_query_plan(turn):
    api = submit(
        turn, "先查询2027年1月产品A的需求，再查询产品B的优先级，再查询4日的工作日历，最后查L2产能"
    )
    item = history(api, turn)
    assert statuses(item) == ["done"] * 4
    for s, value in zip(item["plan"]["steps"], ["473", "高", "开工", "150"], strict=True):
        assert value in s["result"]


def test_missing_stops_page(turn):
    api = submit(turn, "先查2027年1月L99的产能，然后打开生产能力页面")
    assert statuses(history(api, turn)) == ["failed", "skipped"]


@pytest.mark.parametrize(
    "q",
    [
        "先查询需求，然后自动保存",
        "先打开产能页，然后删除L2",
        "打开日历，再定位2027年2月30日",
        "先预填L1产能为250，再切换到工作日历",
        "先打开产能页，然后执行脚本",
        "再".join(["打开产能页"] * 9),
    ],
)
def test_invalid_plan(turn, q):
    assert "".join(stream("demo", "demo", [{"role": "user", "content": q}], {}, turn))
    item = history(login(turn), turn)
    assert not item["plan"] and item["tool_events"] == []


@pytest.mark.parametrize(
    "patch",
    [
        {"depends_on": 2},
        {"depends_on": 9},
        {"source": 1},
        {"op": "save"},
        {"op": "edit"},
        {"kind": "priority"},
        {"url": "https://example.org"},
    ],
)
def test_reject_model_plan(patch):
    parts = planner.split(Q)
    raw = planner.offline(parts, None)
    raw["steps"][1].update(patch)
    with pytest.raises(ValueError):
        supervisor.compile_plan(parts, raw, None)


def test_filter_carries_over():
    parts = planner.split("先打开2027年1月的生产能力，再筛选支持产品B的产线，然后定位L2")
    args = supervisor.compile_plan(parts, planner.offline(parts, None), None)[-1]["args"]
    assert args["target"] == "L2" and args["keyword"] == "B" and args["products_only"]


def test_old_month_stops_before_next_step(turn):
    api = submit(turn, "打开产能页，定位 L1 并填 250")
    path = pending(api, turn)
    with engine.begin() as conn:
        from datetime import date

        from app.inputs.versions import capture

        capture(
            conn,
            {"workspace_id": "test-" + turn.hex, "month": date(2027, 1, 1)},
            2,
            "manual",
            str(turn),
        )
    assert ack(api, turn, path).is_success
    item = history(api, turn)
    assert statuses(item) == ["done", "failed", "skipped"]
    assert "变化" in item["answer"]


@pytest.mark.parametrize(
    ("q", "field", "value"),
    [
        ("先打开生产需求，再定位产品A，最后填写为0件", "quantity", 0),
        ("先打开工作日历，再定位2027年1月4日，最后预填为休息", "is_working", False),
        ("打开产品优先级，再定位产品B，然后预填为低", "priority", "low"),
        ("先定位L2，然后支持产品填写为A、C", "products", ["A", "C"]),
    ],
)
def test_inherit_target(q, field, value):
    parts = planner.split(q)
    steps = supervisor.compile_plan(parts, planner.offline(parts, None), None)
    assert steps[-1]["args"][field] == value
