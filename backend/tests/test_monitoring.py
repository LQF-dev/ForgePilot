from uuid import uuid4

from sqlalchemy import text
from test_drafts import setup_turn
from test_navigation import login
from test_rbac import demote
from test_task_store import comparison

from app.db import engine
from app.monitoring import alerts, prune, runtime

URL = "/api/v1/monitor"


def test_request_trace_and_scope(turn, other_turn):
    client = login(turn)
    outsider = login(other_turn)
    secret = uuid4().hex
    res = client.get("/api/v1/inputs/2027-01?secret=" + secret)
    ref = res.headers["X-Trace-Id"]
    data = client.get(URL).json()
    assert data["http"]["n"] == 1 and data["http"]["p95"] >= 0
    assert data["recent"][0]["trace_id"] == ref and secret not in str(data)
    assert client.get(URL + "/" + ref).json()["request"]["status"] == 200
    assert outsider.get(URL + "/" + ref).status_code == 404
    assert outsider.get(URL).json()["http"]["n"] == 0
    assert client.get(URL + "?minutes=0").status_code == 422
    demote(turn)
    assert client.get(URL).status_code == 403
    assert client.get(URL + "/" + ref).status_code == 403


def test_trace_chain(turn, other_turn):
    client, _path = setup_turn(turn)
    data = client.get(URL + "/" + str(turn)).json()
    assert len([e for e in data["events"] if e["action"] == "tool.start"]) == 4
    assert "password" not in str(data) and "question" not in str(data)
    assert client.get(URL).json()["tools"]["n"] == 4
    task = comparison(client, turn)
    measured = client.get(URL).json()
    assert measured["work"]["n"] == 1
    ref = next(
        r["trace_id"]
        for r in measured["recent"]
        if r["route"] == "/api/v1/tasks" and r["method"] == "POST"
    )
    jobs = client.get(URL + "/" + ref).json()["jobs"]
    assert len(jobs) == 3 and all(j["task_id"] == task["id"] for j in jobs)
    assert login(other_turn).get(URL + "/" + task["id"]).status_code == 404


def test_config_and_thresholds(monkeypatch):
    monkeypatch.setenv("FORGEPILOT_DEEPSEEK_KEY", "first-secret")
    first = runtime()
    monkeypatch.setenv("FORGEPILOT_DEEPSEEK_KEY", "second-secret")
    assert runtime() == first and "secret" not in str(first)
    assert (
        len(
            alerts(
                {"n": 20, "errors": 1},
                {"samples": 5, "p95": 5001},
                {"worker": False, "attention": 1, "oldest": 31, "missing": 1, "expired": 1},
            )
        )
        == 7
    )
    assert not alerts(
        {"n": 9, "errors": 1},
        {"samples": 4, "p95": 8000},
        {"worker": True, "attention": 0, "oldest": 0, "missing": 0, "expired": 0},
    )


def test_percentile_and_retention(turn):
    client = login(turn)
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO runtime_request
            SELECT gen_random_uuid()::text,workspace_id,id,'GET','/example',200::text,200,x,'fixture',now()
            FROM chat_user CROSS JOIN generate_series(1,20) x WHERE id=:u"""),
            {"u": turn},
        )
    assert client.get(URL).json()["http"]["p95"] == 19
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE runtime_request SET recorded_at=now()-interval '8 days' WHERE actor_id=:u AND elapsed_ms>10"
            ),
            {"u": turn},
        )
    prune()
    with engine.connect() as conn:
        assert (
            conn.scalar(text("SELECT count(*) FROM runtime_request WHERE actor_id=:u"), {"u": turn})
            == 10
        )


def test_explorer_scope_and_nodes(turn, other_turn):
    client, _ = setup_turn(turn)
    task = comparison(client, turn)
    route = URL + "/explorer/view"
    listing = client.get(route).json()
    assert listing["items"][0]["id"] == str(turn)
    nodes = client.get(route, params={"conversation": str(turn)}).json()["nodes"]
    assert len([n for n in nodes if n["kind"] == "tool"]) == 4
    assert all(n["start"] is not None for n in nodes if n["kind"] == "tool")
    assert all(not n["parent"] or n["parent"] in {p["id"] for p in nodes} for n in nodes)
    assert "review_token" not in str(nodes)
    assert "lease_token" not in str(nodes)
    outsider = login(other_turn)
    for params in [{"conversation": str(turn)}, {"task": task["id"]}]:
        assert outsider.get(route, params=params).status_code == 404
    demote(turn)
    assert client.get(route).status_code == 403
