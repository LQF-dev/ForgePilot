"""An online provider selection must not turn a deterministic command into a model request."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from test_navigation import login
from test_rbac import demote
from test_supervisor import Q, ack, history, pending

from app import navigation, providers
from app.db import engine
from app.inputs.drafts import card
from app.tools.protocol import Round
from app.tools.registry import definitions


@pytest.fixture
def ask(monkeypatch, turn):
    monkeypatch.setattr(providers, "models", lambda: {"openai": "fixture"})
    monkeypatch.setattr(
        providers, "request_stream", lambda *a, **kw: pytest.fail("unexpected model call")
    )

    def send(q, ctx=None):
        return "".join(
            providers.stream("openai", "fixture", [{"role": "user", "content": q}], {}, turn, ctx)
        )

    return send


@pytest.mark.parametrize(
    "q,expected",
    [
        ("打开生产能力页面", {"kind": "capacity", "month": "2027-01"}),
        ("帮我打开一下 2027 年 1 月的生产能力页面。", {"kind": "capacity", "month": "2027-01"}),
        ("定位L1", {"target": "L1", "month": "2027-01", "kind": "capacity"}),
        (
            "打开2027年1月的生产能力页面，筛选支持产品B的产线，然后定位L2",
            {
                "target": "L2",
                "month": "2027-01",
                "kind": "capacity",
                "products_only": True,
                "keyword": "B",
            },
        ),
        ("切换到工作日历，筛选开工日", {"kind": "calendar", "month": "2027-01", "keyword": "开工"}),
        ("打开排程管理", {"destination": "planning"}),
        ("打开报告中心", {"destination": "reports"}),
    ],
)
def test_one_read_only_action(ask, turn, q, expected):
    api = login(turn)
    demote(turn)
    with pytest.raises(navigation.AwaitPage):
        ask(q)
    item = history(api, turn)
    assert not item["plan"] and item["pending_action"]["args"] == expected
    path = pending(api, turn)
    assert ack(api, turn, path).is_success
    assert ack(api, turn, path).status_code == 409
    assert not history(api, turn)["pending_action"]


@pytest.mark.parametrize(
    "q,expected",
    [
        ("先查询2027年1月L1的日产能", "200 件/天"),
        ("查询L1的日产能", "200 件/天"),
        ("查2027年1月产品A需求", "473 件"),
        ("2027年1月产品A的需求是多少？", "473 件"),
        ("2027年1月哪些天开工？", "开工"),
        ("查询2027年1月的四类基础数据", "月产能上限"),
        ("查看2027年1月产品B的优先级", "高"),
        ("查一下2027年1月4日的工作日历", "开工"),
    ],
)
def test_exact_read(ask, q, expected):
    assert expected in ask(q, {"month": "2027-01", "form": "closed"})


@pytest.mark.parametrize(
    "q,field,value",
    [
        (Q, "daily_capacity", 250),
        (
            "先查询2027年1月L1的日产能，打开生产能力页面，定位L1，预填日产能为250件，查询L1的日产能",
            "daily_capacity",
            250,
        ),
        ("将2027年1月L1日产能调整为250件", "daily_capacity", 250),
        ("预填2027年1月L1日产能为250件", "daily_capacity", 250),
        ("把2027年1月产品A的需求从473改为0件", "quantity", 0),
        ("2027年1月产品B的优先级改为低", "priority", "low"),
        ("2027年1月4日改为休息", "is_working", False),
    ],
)
def test_only_one_draft(ask, turn, q, field, value):
    api = login(turn)
    before = api.get("/api/v1/inputs/2027-01").json()
    assert "尚未生效" in ask(q)
    item = history(api, turn)
    assert not item["pending_action"] and not item["plan"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE chat_turn SET status='completed' WHERE id=:id"), {"id": turn})
    (change,) = history(api, turn)["draft"]["changes"]
    assert change["after"][field] == value
    assert api.get("/api/v1/inputs/2027-01").json() == before


@pytest.mark.parametrize(
    "q",
    [
        "查询L1的日产能",
        "预填日产能为250件",
        "2027年1月L1和L2日产能改为250件",
        "2027年1月L1支持产品改为A、C",
        "打开2027年1月L1编辑窗口，支持产品填写为A、C",
        "先打开生产能力，再打开需求页面",
        "打开产能页，再删除L2",
        "不要打开生产能力",
        "打开用户管理",
        "打开模型配置",
        "定位L1 L2",
        "2027年1月L1日产能改为250件并保存",
        "把2027年1月产品A需求改为350件，L1日产能改为220件",
        Q.replace("定位L1", "定位L2"),
        "将2027年1月L1日产能从300改为250件",
    ],
)
def test_reject_without_action(ask, turn, q):
    api = login(turn)
    assert ask(q)
    item = history(api, turn)
    assert not item["plan"] and not item["draft"] and not item["pending_action"]
    with engine.connect() as conn:
        assert card(conn, turn) is None


def test_viewer_cannot_create_draft(ask, turn):
    demote(turn)
    assert "只允许查询" in ask("将2027年1月L1日产能改为250件")


def test_unsolicited_model_write_is_rejected():
    assert all(t["function"]["name"].startswith("query_") for t in definitions(writable=True))
    model = Round(False)
    model.calls[0] = {"id": "1", "name": "preview_capacity_change", "args": "{}"}
    with pytest.raises(ValueError, match="查询"):
        model.followup(uuid4())


def test_manual_editor_has_no_prefill_and_cannot_change_products(ask, turn):
    api = login(turn)
    with pytest.raises(navigation.AwaitPage):
        ask("打开2027年1月L1的编辑窗口")
    args = history(api, turn)["pending_action"]["args"]
    assert args["edit"] and args["draft_field"] == "daily_capacity"
    assert "daily_capacity" not in args and "products" not in args
    path = pending(api, turn)
    assert ack(api, turn, path).is_success
    data = {"kind": "capacity", "code": "L1", "products": ["A", "C"], "daily_capacity": 250}
    assert api.post(path + "/draft", json=data).status_code == 409
    with engine.connect() as conn:
        assert card(conn, turn) is None
    data["products"] = ["A", "B"]
    assert api.post(path + "/draft", json=data).json()["status"] == "pending"


@pytest.mark.parametrize("q", ["如何打开生产能力页面？", "如果把L1日产能改为250件会怎样？"])
def test_explanations_only_receive_read_tools(monkeypatch, turn, q):
    monkeypatch.setattr(providers, "models", lambda: {"openai": "fixture"})

    def read_only(*args, **kwargs):
        assert not kwargs.get("scheduling") and not kwargs.get("reporting")
        yield "解释"

    monkeypatch.setattr(providers, "request_stream", read_only)
    assert (
        "".join(providers.stream("openai", "fixture", [{"role": "user", "content": q}], {}, turn))
        == "解释"
    )
    assert not history(login(turn), turn)["pending_action"]
