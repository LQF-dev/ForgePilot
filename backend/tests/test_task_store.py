from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_navigation import login

from app.db import engine
from app.planning.dispatch import run_pending
from app.planning.store import Store

URL = "/api/v1/tasks"


def post(api, url, conversation, key=None, status=200, **args):
    response = api.post(
        url,
        json={"conversation_id": str(conversation), **args},
        headers={"Idempotency-Key": str(key or uuid4())},
    )
    assert response.status_code == status, response.text
    return response.json()


def advance(api, t, conversation, action, **kw):
    return post(
        api,
        URL + "/" + t["id"] + "/resume",
        conversation,
        action=action,
        expected_revision=t["revision"],
        **kw,
    )


def comparison(api, turn):
    t = post(api, URL, turn, month="2027-01")
    job = advance(api, t, turn, "generate", confirmed=True)
    assert job["status"] == "running"
    run_pending(t["id"])
    result = api.get(URL + "/" + t["id"]).json()
    assert result["revision"] == 3 and result["stage"] == "plan_comparison"
    return result


def counts(tid):
    with engine.connect() as c:
        return [
            c.scalar(text(f"SELECT count(*) FROM {table} WHERE task_id=:t"), {"t": tid})
            for table in (
                "planning_history",
                "planning_candidate",
                "planning_outbox",
                "planning_command",
                "production_plan",
            )
        ]


def test_cross_session_replay(turn, other_turn):
    api = login(turn)
    t = comparison(api, turn)
    cid = t["state"]["candidate_ids"][-1]
    key = uuid4()
    selected = advance(api, t, turn, "select", candidate_id=cid, key=key)
    assert selected["revision"] == 4
    url = URL + "/" + t["id"]
    assert login(other_turn).get(url).status_code == 404
    api = login(turn)
    chat = api.post("/api/v1/conversations", json={"title": "B"}).json()["id"]
    before = counts(t["id"])
    for _ in range(2):
        assert api.get(url).json() == selected
    assert counts(t["id"]) == before
    assert api.get(URL).json()[0]["id"] == t["id"]
    assert advance(api, t, turn, "select", candidate_id=cid, key=key) == selected
    advance(api, t, turn, "select", candidate_id="changed", key=key, status=409)
    advance(api, t, turn, "select", candidate_id=cid, status=409)
    args = {"confirmed": True, "candidate_id": cid, "accept_gap": True}
    advance(api, selected, chat, "confirm", **args, status=409)
    key = uuid4()
    args.update(review_token=selected["review_token"], key=key)
    saved = advance(api, selected, chat, "confirm", **args)
    assert saved["state"]["plan_id"] and saved["revision"] == 5
    assert advance(api, selected, chat, "confirm", **args) == saved
    assert api.get(URL + "?conversation_id=" + chat).json()[0]["id"] == t["id"]
    assert len(api.get(url + "/history").json()) == 5
    assert counts(t["id"]) == [5, len(t["candidates"]), 5, 4, 1]
    old = api.get(url + "?revision=4").json()
    assert (
        old["state"] == selected["state"]
        and old["allowed_actions"] == []
        and not old["review_token"]
    )
    child = advance(api, selected, chat, "fork")
    assert child["parent_id"] == t["id"] and child["revision"] == 1
    assert api.get(url).json() == saved


def test_concurrent_start_and_resume(turn):
    key = uuid4()
    clients = [login(turn), login(turn)]
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda api: post(api, URL, turn, key), clients)
        assert a == b
        key = uuid4()
        c, d = pool.map(
            lambda api: advance(api, a, turn, "update_input", month="2027-01", key=key), clients
        )
    assert c == d and counts(a["id"]) == [2, 0, 2, 2, 0]


def test_atomic_rollback(turn, monkeypatch):
    api = login(turn)
    key = uuid4()
    original = Store.save

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("test rollback")

    with monkeypatch.context() as p:
        p.setattr(Store, "save", fail)
        with pytest.raises(RuntimeError, match="test rollback"):
            post(api, URL, turn, key, month="2027-01")
    assert api.get(URL).json() == []
    t = post(api, URL, turn, key, month="2027-01")
    assert counts(t["id"]) == [1, 0, 1, 1, 0]


def test_missing_candidate(turn):
    api = login(turn)
    t = comparison(api, turn)
    cid = t["state"]["candidate_ids"][0]
    selected = advance(api, t, turn, "select", candidate_id=cid)
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM planning_candidate WHERE task_id=:t AND id=:c"),
            {"t": t["id"], "c": cid},
        )
    old = api.get(URL + "/" + t["id"]).json()
    assert old["missing_candidates"] == [cid] and "confirm" not in old["allowed_actions"]
    advance(
        api,
        selected,
        turn,
        "confirm",
        confirmed=True,
        review_token=selected["review_token"],
        candidate_id=cid,
        accept_gap=True,
        status=409,
    )


def test_month_head(turn):
    api = login(turn)

    def choose(t):
        return advance(api, t, turn, "select", candidate_id=t["state"]["candidate_ids"][0])

    def confirm(t, **kwargs):
        return advance(
            api,
            t,
            turn,
            "confirm",
            confirmed=True,
            candidate_id=t["state"]["selected_candidate_id"],
            review_token=t["review_token"],
            accept_gap=True,
            **kwargs,
        )

    a, b = choose(comparison(api, turn)), choose(comparison(api, turn))
    confirm(a)
    confirm(b, status=409, accept_replacement=True)
    b = choose(b)
    confirm(b, status=409)
    confirm(b, accept_replacement=True)
    with engine.connect() as conn:
        assert conn.execute(
            text(
                "SELECT version,current_plan FROM production_plan WHERE workspace_id=:w ORDER BY version"
            ),
            {"w": "test-" + turn.hex},
        ).all() == [(1, False), (2, True)]


def test_input_changed_and_history(turn):
    api = login(turn)
    t = comparison(api, turn)
    url = URL + "/" + t["id"]
    row = api.get("/api/v1/inputs/2027-01").json()["capacity"][0]
    assert api.put(
        "/api/v1/inputs/2027-01/capacity/" + row["id"] + "?revision=1",
        json={"kind": "capacity", "code": "L1", "products": ["A", "B"], "daily_capacity": 250},
    ).is_success
    stale = api.get(url).json()
    assert stale["current_input_id"] == "2027-01-v2" and "select" not in stale["allowed_actions"]
    adjusted = advance(api, t, turn, "adjust_input", input_version=2)
    assert adjusted["state"]["input_id"] == "2027-01-v2" and not adjusted["candidates"]
    assert api.get(url + "?revision=3").json()["candidates"] == t["candidates"]


def test_expired_token_and_bad_chat(turn, other_turn):
    api = login(turn)
    post(api, URL, other_turn, status=404)
    t = comparison(api, turn)
    cid = t["state"]["candidate_ids"][0]
    t = advance(api, t, turn, "select", candidate_id=cid)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE planning_task SET review_until=now()-interval '1 minute' WHERE id=:id"),
            {"id": t["id"]},
        )
    assert "confirm" not in api.get(URL + "/" + t["id"]).json()["allowed_actions"]
    advance(
        api,
        t,
        turn,
        "confirm",
        candidate_id=cid,
        review_token=t["review_token"],
        confirmed=True,
        accept_gap=True,
        status=409,
    )
    renewed = advance(api, t, turn, "select", candidate_id=cid)
    assert renewed["review_token"] != t["review_token"]


def test_pending_is_durable(turn, other_turn):
    api = login(turn)
    t = post(api, URL, turn, month="2027-01")
    key = uuid4()
    job = advance(api, t, turn, "generate", key=key, confirmed=True)
    api = login(turn)
    run_pending(t["id"])
    assert not run_pending(t["id"])
    path = f"{URL}/{t['id']}/jobs"
    progress = api.get(path).json()
    assert len(progress) == 3 and all(r["status"] == "succeeded" for r in progress)
    assert all({"lease_token", "result", "owner"}.isdisjoint(r) for r in progress)
    outsider = login(other_turn)
    assert outsider.get(path).status_code == 404
    stream = f"{URL}/{t['id']}/events?after=1"
    assert outsider.get(stream).status_code == 404
    response = api.get(stream, headers={"Last-Event-ID": "2"})
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.startswith("id: 3\nevent: revision\ndata: 3\n\n")
    assert "event: progress" in response.text and "succeeded" in response.text
    assert "lease_token" not in response.text and "review_token" not in response.text
    assert "event: progress" in api.get(stream + "0").text
    assert advance(api, t, turn, "generate", key=key, confirmed=True) == job
    assert api.get(URL + "/" + t["id"]).json()["revision"] == 3
    with engine.connect() as c:
        rows = c.execute(
            text(
                "SELECT seq,operation_id,consumed_at FROM planning_outbox WHERE task_id=:t ORDER BY seq"
            ),
            {"t": t["id"]},
        ).all()
        assert (
            len(rows) == 3
            and rows[1].operation_id == job["state"]["pending"]["operation_id"]
            and rows[1].consumed_at
        )


def test_competing_select(turn):
    api = login(turn)
    t = comparison(api, turn)

    def choose(cid):
        return (
            login(turn)
            .post(
                URL + "/" + t["id"] + "/resume",
                json={
                    "conversation_id": str(turn),
                    "expected_revision": 3,
                    "action": "select",
                    "candidate_id": cid,
                },
                headers={"Idempotency-Key": str(uuid4())},
            )
            .status_code
        )

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(choose, t["state"]["candidate_ids"][:2])) == [200, 409]
    assert counts(t["id"])[0] == 4
