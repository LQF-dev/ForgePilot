"""Real tool events and PostgreSQL data, with no remote AI calls."""

import pytest
from sqlalchemy import event, text
from test_navigation import login
from test_schedule_assistant import ask

from app import providers
from app.db import engine
from app.query_router import month_of


@pytest.fixture
def send(turn, monkeypatch):
    api = login(turn)
    monkeypatch.setattr("app.chat.models", lambda: {"demo": "demo", "openai": "test-model"})
    monkeypatch.setattr(
        providers, "request_stream", lambda *a, **kw: pytest.fail("unexpected model call")
    )

    def run(q, provider="demo"):
        return ask(api, turn, q, provider=provider)

    return run


def february(turn):
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO production_demand(workspace_id,month,code,quantity)
        VALUES (:w,'2027-02-01','A',550),(:w,'2027-02-01','B',0)"""),
            {"w": "test-" + turn.hex},
        )
        conn.execute(
            text("""INSERT INTO product_priority(workspace_id,month,code,priority)
        VALUES (:w,'2027-02-01','B','high')"""),
            {"w": "test-" + turn.hex},
        )


def test_continuations(send, turn):
    february(turn)
    assert "473 件" in send("查询2027年1月产品A的需求量")["answer"]
    assert "550 件" in send("那2月份呢？", "openai")["answer"]
    reply = send("比1月份增加了多少？")
    assert "增加 77 件" in reply["answer"] and "16.28%" in reply["answer"]
    assert len(reply["tool_events"]) == 4
    assert "B：0 件" in send("产品B呢？")["answer"]
    assert "B：高" in send("它的优先级呢？", "openai")["answer"]
    assert "2027-01" in send("上个月呢？")["answer"]
    assert "B：高" in send("2027-02")["answer"]


def test_calendar_and_capacity(send):
    assert "200 件/天" in send("查询2027年1月L1的产能")["answer"]
    assert "150 件/天" in send("那L2呢？")["answer"]
    assert "开工 2 天" in send("查询工作日历")["answer"]
    assert "开工 1 天" in send("那4号呢？")["answer"]
    assert "休息日（6）" in send("6号呢？")["answer"]


def test_ambiguity_no_stale_fallback(send):
    assert "请明确" in send("那2月份呢？")["answer"]
    send("查询2027年1月生产需求")
    assert not send("它的优先级呢？")["tool_events"]
    send("查询2027年1月产品A的需求")
    assert "不能当作零" in send("2月份呢？")["answer"]
    assert not send("它的优先级呢？")["tool_events"]
    send("查询2027年1月的四类基础数据")
    assert not send("那2月份呢？")["tool_events"]


def test_requery_and_zero_base(send, turn):
    february(turn)
    send("查询2027年1月产品B的需求")
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE production_demand SET quantity=999 WHERE workspace_id=:w AND code='B' AND month='2027-01-01'"
            ),
            {"w": "test-" + turn.hex},
        )
    result = send("跟2月比呢？")["answer"]
    assert "基期为零" in result and "999 件" in result


def test_month_boundaries():
    assert month_of("2027-12", "下个月") == "2028-01"
    assert month_of("2027-01", "上月") == "2026-12"
    with pytest.raises(ValueError):
        month_of("2027-01", "13月")


def test_history_sql_only_for_chat(send, monkeypatch):
    seen = []

    def capture(conn, cursor, statement, *_):
        if "prev.question, prev.answer" in statement:
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        send("查询2027年1月产品A的需求")
        send("那2月呢？")
        send("生成2027年1月生产计划")
        send("生成2027年1月排程报告")
        assert not seen
        monkeypatch.setattr(providers, "models", lambda: {"openai": "test-model"})

        def model(*args):
            assert len(args[2]) == 5
            yield "完成"

        monkeypatch.setenv("FORGEPILOT_CHAT_HISTORY_MAX_TURNS", "2")
        monkeypatch.setattr(providers, "request_stream", model)
        assert send("什么是产销协同？", "openai")["answer"] == "完成"
        assert len(seen) == 1
    finally:
        event.remove(engine, "before_cursor_execute", capture)


@pytest.mark.parametrize("provider", ["demo", "openai"])
def test_pair_requires_explicit_object(send, provider):
    rows = send("查询2027年1月产品A和产品B的需求", provider)["answer"]
    assert "A：473" in rows and "B：300" in rows
    question = send("那它的优先级呢？", provider)
    assert question["answer"] == "你想查询产品 A 还是产品 B 的优先级？"
    assert not question["tool_events"]
    reply = send("B", provider)
    assert "B：高" in reply["answer"]
    assert reply["tool_events"][0]["args"] == {"month": "2027-01", "product": "B"}
    assert "A：中" in send("产品A呢？", provider)["answer"]


def test_only_candidates_and_corrected_month(send, turn):
    february(turn)
    send("查询2027年1月产品A和产品B的需求")
    prompt = send("那2月份它的优先级呢？")["answer"]
    assert "优先级" in prompt
    rejected = send("C")
    assert rejected["answer"] == prompt and not rejected["tool_events"]
    assert "2027-02 · 产品优先级\nB：高" in send("选产品B")["answer"]


def test_choice_not_reused_after_topic_change(send):
    send("查询2027年1月产品A和产品B的需求")
    send("那它的优先级呢？")
    send("查询2027年1月L1日产能")
    assert not send("B")["tool_events"]


@pytest.mark.parametrize(
    "change", ["updated_at=now()-interval '31 minutes'", "page_context='{}'", "status='failed'"]
)
def test_scope_boundaries(send, change):
    last = send("2027年1月产品A的需求")
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE chat_turn SET {change} WHERE id=:id"), {"id": last["id"]})
    assert not send("它的优先级呢？")["tool_events"]


def test_worker_page_skips_chat_history(turn, monkeypatch):
    from app.generation import run_one

    monkeypatch.setattr(
        "app.chat_context.load_messages", lambda *a, **kw: pytest.fail("chat history loaded")
    )
    # Never claim another conversation's queued work when a demo worker is running.
    monkeypatch.setattr(
        "app.generation.claim", lambda: (turn, "demo", "demo", "打开生产能力页面", None)
    )
    assert run_one()
    with engine.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT kind FROM turn_event WHERE turn_id=:id ORDER BY seq DESC LIMIT 1"),
                {"id": turn},
            )
            == "page.action"
        )


def test_history_budget(send, monkeypatch):
    send("查询2027年1月产品A需求")
    monkeypatch.setenv("FORGEPILOT_CHAT_HISTORY_MAX_CHARS", "10")
    monkeypatch.setattr(providers, "models", lambda: {"openai": "test-model"})

    def model(*args):
        assert args[2] == [{"role": "user", "content": "你好"}]
        yield "好的"

    monkeypatch.setattr(providers, "request_stream", model)
    assert send("你好", "openai")["answer"] == "好的"


def test_retry_does_not_stream_stale_answer(send, monkeypatch):
    monkeypatch.setattr(providers, "models", lambda: {"openai": "test-model"})
    calls = []

    def model(provider, model, history, counts, turn, tools, start):
        calls.append(tools)
        if len(calls) == 1:
            yield "历史答案 888 件"
        elif len(calls) == 2:
            assert "重新查询" in history[-1]["content"]
            yield "不应显示的旁白"
            turn.calls[0] = {
                "name": "query_production_demand",
                "id": "qa1",
                "args": '{"month":"2027-01","product":"A"}',
            }
            turn.calls[1] = {
                "name": "query_production_demand",
                "id": "qa2",
                "args": '{"month":"2027-01","product":"B"}',
            }
        else:
            assert "473" in history[-2]["content"] and "300" in history[-1]["content"]
            yield "A 多 173 件"

    monkeypatch.setattr(providers, "request_stream", model)
    result = send("咱们再看看一月份的A跟B，哪款产品的生产需求多一点？", "openai")
    assert calls == [True, True, False]
    assert result["answer"] == "A 多 173 件" and len(result["tool_events"]) == 4
    assert send("那它的优先级呢？", "openai")["answer"] == "你想查询产品 A 还是产品 B 的优先级？"
    assert "B：高" in send("B", "openai")["answer"]


def test_unverified_numbers_are_withheld(send, monkeypatch):
    monkeypatch.setattr(providers, "models", lambda: {"openai": "test-model"})
    calls = []

    def model(*args):
        calls.append(1)
        yield "原先是 999 件"

    monkeypatch.setattr(providers, "request_stream", model)
    answer = send("帮忙看看刚才的产品需求相差几件？", "openai")["answer"]
    assert "无法核实" in answer and "999" not in answer
    assert len(calls) == 2


@pytest.mark.parametrize(
    "q", ["如何操作生产需求页面？", "什么是生产需求？", "请解释为什么产能会下降", "你好"]
)
def test_explanations_do_not_force_reads(q):
    from app.query_router import needs_fresh_data

    assert not needs_fresh_data(q)
