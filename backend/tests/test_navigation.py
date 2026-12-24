"""Navigation is a read-only UI request; the submitted turn waits for a browser result."""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import navigation as nav
from app.auth import digest
from app.db import engine
from app.main import app
from app.providers import stream


@pytest.mark.parametrize(
    ("q", "kind", "month", "keyword", "target"),
    [
        ("打开2027年1月生产能力并定位L1", "capacity", "2027-01", "", "L1"),
        ("切换到工作日历，筛选开工日", "calendar", "2027-01", "开工", ""),
        ("帮我选中2027年1月6日", "calendar", "2027-01", "", "2027-01-06"),
        ("切换到生产需求，定位产品B", "demand", "2027-01", "", "B"),
        ("切换到2027年2月", "capacity", "2027-02", "", ""),
        ("切换到产品优先级并选中产品C", "priority", "2027-01", "", "C"),
        ("打开优先级页面，筛选高优先级", "priority", "2027-01", "高", ""),
        ("筛选支持产品B的产线并高亮L2", "capacity", "2027-01", "B", "L2"),
        ("清除筛选", "capacity", "2027-01", "", ""),
    ],
)
def test_parse(q: str, kind: str, month: str, keyword: str, target: str) -> None:
    assert nav.intent(q)
    ctx = {"kind": "capacity", "month": "2027-01"}
    m = nav.parse_month(q, ctx)
    cmd = nav.check(nav.Navigation.model_validate(nav.offline(q, ctx, m)), q, m)
    assert (cmd.kind, cmd.month, cmd.keyword, cmd.target) == (kind, month, keyword, target)


@pytest.mark.parametrize(
    "q",
    [
        "打开后台管理页面",
        "定位2027年2月30日",
        "定位L1和L2",
        "打开2027年13月需求",
        "打开产能并修改日产能",
        "打开https://example.com",
        "不要跳转到生产能力",
        "定位产品A",
    ],
)
def test_no_dispatch(turn, q: str) -> None:
    assert "".join(stream("demo", "demo", [{"role": "user", "content": q}], {}, turn))
    assert not nav.intent("我选中了哪条记录？")
    assert not nav.intent("当前选中的是哪一条？")


def login(turn: UUID) -> TestClient:
    token = uuid4().hex
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO chat_session(digest,user_id) VALUES(:d,:u)"),
            {"d": digest(token), "u": turn},
        )
    api = TestClient(app, headers={"X-ForgePilot": "web"})
    api.cookies.set("fp_session", token)
    return api


def test_receipt(turn: UUID, other_turn: UUID) -> None:
    client = login(turn)
    before = client.get("/api/v1/inputs/2027-01").json()
    with pytest.raises(nav.AwaitPage):
        list(stream("demo", "demo", [{"role": "user", "content": "打开产能页并定位L2"}], {}, turn))
    url = f"/api/v1/conversations/{turn}/turns"
    item = client.get(url).json()[0]
    assert item["status"] == "streaming" and item["answer"] == ""
    action = item["pending_action"]
    assert action["args"]["target"] == "L2"
    endpoint = f"/api/v1/turns/{turn}/page-actions/{action['id']}/result"
    result = {"outcome": "ok", "count": 2}
    headers = {"Idempotency-Key": str(turn)}
    assert login(other_turn).post(endpoint, json=result, headers=headers).status_code == 404
    assert (
        client.post(endpoint, json=result, headers={"Idempotency-Key": str(uuid4())}).status_code
        == 409
    )
    assert client.post(endpoint, json={**result, "count": 0}, headers=headers).status_code == 422
    assert (
        client.post(endpoint, json={**result, "script": "bad"}, headers=headers).status_code == 422
    )
    assert client.post(endpoint, json=result, headers=headers).is_success
    assert client.post(endpoint, json=result, headers=headers).status_code == 409
    final = client.get(url).json()[0]
    assert final["pending_action"] is None and "已定位并高亮 L2" in final["answer"]
    assert len(final["tool_events"]) == 2
    assert client.get("/api/v1/inputs/2027-01").json() == before


def test_timeout(turn: UUID) -> None:
    client = login(turn)
    with pytest.raises(nav.AwaitPage):
        nav.dispatch(turn, nav.Navigation(kind="calendar", month="2027-02"), {})
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE chat_turn SET updated_at=now()-interval '40 seconds' WHERE id=:t"),
            {"t": turn},
        )
        nav.expire_actions(conn)
        nav.expire_actions(conn)
    item = client.get(f"/api/v1/conversations/{turn}/turns").json()[0]
    assert item["status"] == "completed" and "未收到" in item["answer"]
    assert len(item["tool_events"]) == 2
