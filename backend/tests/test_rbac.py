"""Use real sessions and the dedicated PostgreSQL instance, including stale cards."""

from uuid import UUID, uuid4

from sqlalchemy import text
from test_drafts import batch, confirm, inputs, setup_turn
from test_navigation import login
from test_task_store import URL, advance, post

from app.db import engine
from app.providers import stream
from app.tools.demo import propose
from app.tools.executor import execute
from app.tools.registry import definitions

members = "/api/v1/members"
viewer = {"roles": ["viewer"], "enabled": True}


def test_members_and_workspace(turn, other_turn):
    owner = login(turn)
    outsider = login(other_turn)
    assert owner.patch(f"{members}/{turn}", json=viewer).status_code == 409
    account = {"username": "v-" + uuid4().hex, "password": uuid4().hex}
    assert (
        owner.post(members, json={**account, **viewer, "workspace_id": "demo"}).status_code == 422
    )
    created = owner.post(members, json={**account, **viewer})
    assert created.status_code == 201, created.text
    uid = UUID(created.json()["id"])
    path = f"{members}/{uid}"
    try:
        assert outsider.patch(path, json=viewer).status_code == 404
        assert str(uid) not in outsider.get(members).text
        task = post(owner, URL, turn, month="2027-01")
        client = login(uid)
        assert client.get(inputs).json() == owner.get(inputs).json()
        assert client.get(members).status_code == 403
        assert client.get(f"/api/v1/conversations/{turn}/turns").status_code == 404
        assert client.get("/api/v1/reports").status_code == 200
        assert (
            client.post(inputs, json={"kind": "demand", "code": "ZZ", "quantity": 4}).status_code
            == 403
        )
        assert owner.patch(path, json={**viewer, "roles": ["planner"]}).status_code == 200
        assert (
            client.post(inputs, json={"kind": "demand", "code": "ZZ", "quantity": 4}).status_code
            == 201
        )
        assert "ZZ" in owner.get(inputs).text
        assert "ZZ" not in outsider.get(inputs).text

        assert client.get(URL + "/" + task["id"]).status_code == 404
        assert owner.patch(path, json={**viewer, "roles": ["admin"]}).status_code == 200
        assert client.get(members).status_code == 200
        assert client.get(inputs).status_code == 403
        assert client.get("/api/v1/conversations").status_code == 403
        assert owner.patch(path, json={**viewer, "enabled": False}).status_code == 200
        assert client.get("/api/v1/me").status_code == 401
        assert client.post("/api/v1/auth/login", json=account).status_code == 401
        assert owner.patch(path, json=viewer).status_code == 200
        assert client.get("/api/v1/me").status_code == 401
        assert client.post("/api/v1/auth/login", json=account).status_code == 200
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM chat_user WHERE id=:id"), {"id": uid})


def demote(turn):
    with engine.begin() as c:
        c.execute(text("UPDATE chat_user SET roles=ARRAY['viewer'] WHERE id=:id"), {"id": turn})


def test_stale_confirmation(turn):
    client, url = setup_turn(turn)
    task = post(client, URL, turn, month="2027-01")
    before = client.get(inputs).json()
    demote(turn)
    assert client.post(url, json=confirm).status_code == 403
    assert client.get(inputs).json() == before
    advance(client, task, turn, "confirm", status=403, confirmed=True)
    saved = client.get(URL + "/" + task["id"]).json()
    assert saved["revision"] == task["revision"]
    assert not saved["allowed_actions"] and saved["review_token"] is None
    source = {"target": {"plan_id": uuid4().hex}}
    assert client.post("/api/v1/reports/analyze", json=source).status_code == 403
    assert (
        client.post("/api/v1/reports/export", json={**source, "format": "pdf"}).status_code == 403
    )
    assert (
        client.post(
            f"/api/v1/turns/{turn}/report/{uuid4().hex}/retry", json={"revision": 1, "attempts": 0}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/turns/{turn}/schedule", json={"action": "run", "expected_revision": 1}
        ).status_code
        == 403
    )


def test_tool_authorization(turn):
    demote(turn)
    assert all(x["function"]["name"].startswith("query_") for x in definitions(writable=False))
    assert len(definitions(True, writable=False)) == 4
    assert execute(turn, [("query_production_demand", {"month": "2027-01"})])[0]["matched"]
    assert "无权" in execute(turn, propose(batch))[0]["error"]
    for q in ["生成2027年1月生产计划", "生成2027年1月排程报告"]:
        assert "当前角色" in "".join(
            stream("demo", "demo", [{"role": "user", "content": q}], {}, turn)
        )
    with engine.connect() as c:
        assert not c.scalar(text("SELECT 1 FROM input_draft WHERE turn_id=:id"), {"id": turn})
