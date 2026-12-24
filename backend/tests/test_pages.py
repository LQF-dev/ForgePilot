import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth import digest
from app.db import engine
from app.main import app
from app.pages import PAGES, PageContext, context_reply, public, resolve
from app.tools.executor import execute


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


def test_page_contract(turn: UUID, other_turn: UUID) -> None:
    api = login(turn)
    assert api.get("/api/v1/me").json()["pages"] == PAGES
    assert len(PAGES) == 4
    row = api.get("/api/v1/inputs/2027-01").json()["capacity"][0]
    other = login(other_turn).get("/api/v1/inputs/2027-01").json()["capacity"][0]
    cid = api.post("/api/v1/conversations", json={"title": "page"}).json()["id"]
    url = f"/api/v1/conversations/{cid}/turns"
    headers = {"Idempotency-Key": str(uuid4())}
    ctx = {
        "kind": "capacity",
        "month": "2027-01",
        "version": 1,
        "row_id": row["id"],
        "form": "edit",
        "dirty": True,
    }

    def send(**kw: Any):
        return api.post(
            url,
            json={"question": "我选中了哪条记录？", "page_context": {**ctx, **kw}},
            headers=headers,
        )

    assert send(kind="unknown").status_code == 422
    assert send(record={"daily_capacity": 999}).status_code == 422
    assert send(workspace_id="test").status_code == 422
    assert send(row_id=other["id"]).status_code == 409
    assert send(form="closed").status_code == 422
    r = send()
    assert r.status_code == 202
    assert send().json() == r.json()
    assert send(dirty=False).status_code == 409
    page = api.get(url).json()[0]["page_context"]
    assert page["record"] == {"code": "L1", "daily_capacity": 200, "products": ["A", "B"]}
    assert page["dirty"] and "row_id" not in page
    assert "未保存" in (context_reply("有未保存的修改吗？", page) or "")


@pytest.mark.parametrize("kind", list(PAGES))
def test_page_fields(turn: UUID, kind: str) -> None:
    api = login(turn)
    row = api.get("/api/v1/inputs/2027-01").json()[kind][0]
    ctx = PageContext.model_validate(
        {"kind": kind, "month": "2027-01", "version": 1, "row_id": row["id"]}
    )
    with engine.begin() as c:
        saved = public(resolve(c, str(turn), ctx))
    assert set(saved["record"]) == set(PAGES[kind]["fields"])
    assert row["id"] not in json.dumps(saved)
    assert saved["title"] in (context_reply("当前页面", saved) or "")


def test_history_context(turn: UUID) -> None:
    api = login(turn)
    base = "/api/v1/inputs/2027-01"
    row = api.get(base).json()["capacity"][0]
    api.put(
        base + "/capacity/" + row["id"] + "?revision=1",
        json={"kind": "capacity", "code": "L1", "daily_capacity": 276, "products": ["A", "B"]},
    ).raise_for_status()
    ctx = PageContext(kind="capacity", month="2027-01", version=1, row_id=row["id"])
    with engine.begin() as c:
        saved = resolve(c, str(turn), ctx)
        assert saved["historical"] and saved["record"]["daily_capacity"] == 200
        c.execute(
            text("UPDATE chat_turn SET page_context=CAST(:p AS jsonb) WHERE id=:id"),
            {"id": turn, "p": json.dumps(saved)},
        )
    results = execute(
        turn,
        [
            ("query_production_capacity", {"month": "2027-01", "line": "L1"}),
            ("query_working_calendar", {"month": "2027-01"}),
        ],
    )
    assert results[0]["daily_units"] == 200 and results[0]["page_version"] == 1
    assert results[1]["working"] == [4, 5]
    assert execute(
        turn,
        [("preview_capacity_change", {"month": "2027-01", "code": "L1", "daily_capacity": 400})],
    )[0]["error"]
    assert api.get(base).json()["capacity"][0]["daily_capacity"] == 276
