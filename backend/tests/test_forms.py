"""Browser acknowledgements and draft decisions use separate transactions."""

from uuid import UUID

import pytest
from sqlalchemy import text
from test_navigation import login

from app import forms, navigation
from app.db import engine
from app.providers import stream

MONTH = "2027-01"
URL = "/api/v1/inputs/" + MONTH
LINE = "打开2027年1月L1的编辑窗口，日产能从200填写成250件，先不要保存"
RECORD = {"kind": "capacity", "code": "L1", "products": ["A", "B"], "daily_capacity": 260}


def start(turn: UUID, q: str):
    api = login(turn)
    before = api.get(URL).json()
    with pytest.raises(navigation.AwaitPage):
        # Seed an action issued by the previous release to verify pending form recovery.
        cmd = forms.validate(forms.offline(q, MONTH, None), q, MONTH, None)
        navigation.dispatch(turn, cmd, {}, q)
    action = api.get(f"/api/v1/conversations/{turn}/turns").json()[0]["pending_action"]
    endpoint = f"/api/v1/turns/{turn}/page-actions/{action['id']}"
    assert action["args"]["edit"] and action["args"]["revision"] == 1
    return api, before, endpoint, action["args"]


def acknowledge(api, endpoint, turn):
    assert api.post(
        endpoint + "/result",
        json={"outcome": "ok", "count": 1},
        headers={"Idempotency-Key": str(turn)},
    ).is_success


@pytest.mark.parametrize(
    ("q", "record", "field", "suggested"),
    [
        (LINE, RECORD, "daily_capacity", 250),
        (
            "打开产品A的需求编辑窗口，填写为0件",
            {"kind": "demand", "code": "A", "quantity": 0},
            "quantity",
            0,
        ),
        (
            "打开2027年1月4日的工作日历编辑窗口，填写为休息",
            {"kind": "calendar", "work_date": "2027-01-04", "is_working": False},
            "is_working",
            False,
        ),
        (
            "打开产品B的优先级编辑窗口，预填为低",
            {"kind": "priority", "code": "B", "priority": "low"},
            "priority",
            "low",
        ),
        (
            "打开L1编辑窗口，支持产品填写为A、C",
            dict(RECORD, daily_capacity=200, products=["A", "C"]),
            "products",
            ["A", "C"],
        ),
    ],
)
def test_review_and_apply(turn: UUID, q, record, field, suggested):
    api, before, path, args = start(turn, q)
    assert args[field] == suggested
    url = path + "/draft"
    assert api.post(url, json=record).status_code == 409
    acknowledge(api, path, turn)
    draft = api.post(url, json=record).json()
    assert draft["status"] == "pending"
    assert draft["changes"][0]["after"][field] == record[field]
    assert api.post(url, json=record).json()["id"] == draft["id"]
    assert api.get(URL).json() == before
    decision = f"/api/v1/input-drafts/{draft['id']}/decision"
    for _ in range(2):
        response = api.post(decision, json={"action": "confirm", "base_version": 1})
        assert response.json()["applied_version"] == 2
    key = "work_date" if "work_date" in record else "code"
    row = next(r for r in api.get(URL).json()[record["kind"]] if r[key] == record[key])
    assert row[field] == record[field] and row["revision"] == 2


def test_target_after_verb():
    q = "打开2027年1月产能，预填 L1 为 250"
    cmd = forms.validate(forms.offline(q, MONTH, None), q, MONTH, None)
    assert (cmd.kind, cmd.target, cmd.daily_capacity) == ("capacity", "L1", 250)


def test_review_scope(turn: UUID, other_turn: UUID):
    api, before, path, _ = start(turn, "打开L1的编辑窗口")
    acknowledge(api, path, turn)
    url = path + "/draft"
    assert login(other_turn).post(url, json=RECORD).status_code == 404
    assert api.post(url, json=dict(RECORD, code="L2")).status_code == 409
    assert api.post(url, json=dict(RECORD, confirm=True)).status_code == 422
    assert api.post(url, json=dict(RECORD, daily_capacity=200)).status_code == 409
    draft = api.post(url, json=RECORD).json()
    assert api.post(url, json=dict(RECORD, daily_capacity=261)).status_code == 409
    assert (
        api.post(
            f"/api/v1/input-drafts/{draft['id']}/decision",
            json={"action": "cancel", "base_version": 1},
        ).json()["status"]
        == "cancelled"
    )
    assert api.get(URL).json() == before


def test_old_form(turn: UUID):
    api, _, path, _ = start(turn, LINE)
    acknowledge(api, path, turn)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE production_capacity SET revision=revision+1 WHERE workspace_id=:w AND code='L1'"
            ),
            {"w": "test-" + turn.hex},
        )
    assert api.post(path + "/draft", json=RECORD).status_code == 409
    assert api.get(f"/api/v1/conversations/{turn}/turns").json()[0]["draft"] is None


@pytest.mark.parametrize(
    "q",
    [
        "打开L1编辑窗口并直接保存",
        "打开L1和L2编辑窗口",
        "打开L1编辑窗口，日产能从300填写成250",
        "打开2027年2月30日的编辑窗口",
        "不要打开L1的编辑窗口",
        "打开L1编辑窗口，填写为-3件",
    ],
)
def test_refuse(turn: UUID, q):
    assert "".join(stream("demo", "demo", [{"role": "user", "content": q}], {}, turn))


@pytest.mark.parametrize(
    "extra",
    [
        {"quantity": 250},
        {"daily_capacity": 99},
        {"save": True},
        {"target": "L2"},
        {"month": "2027-02"},
    ],
)
def test_model_arguments(extra):
    with pytest.raises(ValueError):
        forms.validate(
            {"kind": "capacity", "target": "L1", "month": MONTH, **extra}, LINE, MONTH, None
        )
