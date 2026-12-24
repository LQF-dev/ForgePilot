"""Read-only archive over actual formal exports, across replacements and owners."""

import time

from test_navigation import login
from test_reports import confirm
from test_task_store import URL, advance, comparison, counts

from app.reports import worker

ROOT = "/api/v1/reports"


def create(api, turn, baseline=None):
    t = comparison(api, turn)
    plan = confirm(api, t, turn, replace=bool(baseline))
    path = URL + "/" + t["id"]
    task = api.get(path).json()
    args = {"baseline": baseline} if baseline else {}
    started = advance(api, task, turn, "export", format="xlsx", **args)
    rid = started["state"]["pending"]["operation_id"]
    for _ in range(100):
        job = worker.claim("center-test", t["id"])
        if job:
            worker.execute(job)
        worker.merge(t["id"])
        if api.get(path).json()["status"] == "completed":
            return rid, plan
        time.sleep(0.1)
    raise AssertionError("Report not completed")


def test_versions_and_scope(turn, other_turn):
    api = login(turn)
    assert api.get(ROOT).json()["total"] == 0
    rid, plan = create(api, turn)
    old = api.get(ROOT + "/" + rid).json()
    newer, _ = create(api, turn, plan)
    result = api.get(ROOT + "?month=2027-01&status=completed&limit=1").json()
    assert result["total"] == 2 and result["counts"] == {"completed": 2}
    assert result["items"][0]["id"] == newer
    assert "snapshot" not in result["items"][0]
    assert api.get(ROOT + "?offset=1").json()["items"][0]["id"] == rid
    assert api.get(ROOT + "?month=2027-02").json()["items"] == []
    assert api.get(ROOT + "?status=partial").json()["total"] == 0
    before = counts(old["task_id"])
    detail = login(turn).get(ROOT + "/" + rid).json()
    assert not detail["current_plan"] and detail["version"] == 1
    assert detail["analysis"] == old["analysis"] and detail["tables"] == old["tables"]
    assert len(detail["tables"]) == 8 and [v["version"] for v in detail["versions"]] == [2, 1]
    assert [h["action"] for h in detail["history"]] == ["report_ready", "export", "confirm"]
    assert all("content" not in s for s in detail["steps"])
    assert counts(old["task_id"]) == before
    latest = api.get(ROOT + "/" + newer).json()
    assert latest["current_plan"] and latest["baseline"]["plan_id"] == plan["plan_id"]
    assert len(latest["tables"]) == 15 and latest["delta"]["produced"] == 0
    other = login(other_turn)
    assert other.get(ROOT).json()["items"] == []
    assert other.get(ROOT + "/" + rid).status_code == 404
    assert other.get(ROOT + "/" + rid + "/files/xlsx").status_code == 404


def test_invalid_filters(turn):
    api = login(turn)
    for query in ["month=2027-13", "limit=999", "offset=-1", "status=bogus"]:
        assert api.get(ROOT + "?" + query).status_code == 422
