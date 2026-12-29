"""B04. Pure arithmetic plus historical reads against the isolated demo workspace."""

from datetime import date

import pytest
from sqlalchemy import text
from test_navigation import login
from test_schedule_assistant import ask, decide, finish
from test_task_store import URL, advance, comparison, counts

from app.db import engine
from app.planning.dispatch import run_pending
from app.reports.metrics import calculate, compare, percent, points
from app.scheduling.demo import example
from app.scheduling.engine import schedule
from app.scheduling.inputs import freeze
from app.scheduling.validation import Allocation, InvalidPlan

REPORT = "/api/v1/reports/preview"
MONTH = "2027-01"
D4, D5 = date(2027, 1, 4), date(2027, 1, 5)


def test_hand_calculation_and_reconciliation():
    base = freeze(MONTH, 1, example())
    rows = schedule(base).candidates[1].rows
    a = calculate(base, rows)
    assert a.summary.demand == 800 and a.summary.capacity == a.summary.produced == 700
    assert a.summary.shortage == 100 and a.summary.fulfillment_pct == 87.5
    assert a.summary.utilization_pct == 100 and a.summary.spread == a.summary.remaining == 0
    assert a.products["C"].produced == 100 and a.products["C"].fulfillment_pct == 50
    assert a.products["C"].reason and a.products["B"].priority == "high"
    assert a.lines["L1"].produced == 400 and a.lines["L2"].produced == 300
    assert list(a.days) == [D4, D5] and a.days[D4].produced == 350
    second = freeze(MONTH, 2, example(250))
    b = calculate(second, schedule(second).candidates[0].rows)
    delta = compare(a, b)
    assert delta.products["C"].fulfillment_pp == 50
    assert delta.lines["L1"].daily_capacity == 50
    assert delta.days[D4].produced == delta.days[D5].produced == 50
    assert compare(b, a).summary.fulfillment_pp == -12.5
    assert compare(a, a).summary.produced == 0


def test_idle_days_lines_and_undefined_rates():
    source = example()
    source["demand"][2]["quantity"] = 0
    source["capacity"].append({"code": "L3", "daily_capacity": 0, "products": ["C"]})
    data = freeze(MONTH, 1, source)
    partial = calculate(data, (Allocation(D4, "L1", "A", 150),))
    assert partial.products["C"].fulfillment_pct is None
    assert partial.lines["L3"].utilization_pct is None
    assert partial.lines["L2"].utilization_pct == 0 and partial.days[D5].produced == 0
    assert partial.summary.remaining == 550 and partial.summary.spread == 150
    assert partial.lines["L1"].utilization_pct == 37.5
    assert partial.days[D4].utilization_pct == 42.86
    assert partial.summary.utilization_pct == 21.43
    for row in source["calendar"]:
        row["is_working"] = False
    for row in source["demand"]:
        row["quantity"] = 0
    empty = calculate(freeze(MONTH, 2, source), ())
    assert empty.summary.fulfillment_pct is empty.summary.utilization_pct is None
    removed = compare(partial, empty)
    assert removed.days[D4].presence == "removed" and removed.days[D4].produced == -150
    assert removed.days[D4].utilization_pp is removed.summary.fulfillment_pp is None
    assert compare(empty, partial).days[D5].presence == "added"


def test_align_by_code_and_round_only_at_end():
    assert percent(1, 3) == 33.33 and percent(2, 3) == 66.67 and points(1, 3, 2, 3) == 33.33
    a = calculate(freeze(MONTH, 1, example()), ())
    source = example()
    source["demand"].append({"code": "D", "quantity": 20})
    source["priority"].append({"code": "D", "priority": "low"})
    source["priority"][0]["priority"] = "high"
    source["capacity"][0]["products"].append("D")
    source["capacity"].pop()
    b = calculate(freeze(MONTH, 2, source), ())
    delta = compare(a, b)
    assert delta.products["D"].presence == "added" and delta.products["D"].shortage == 20
    assert delta.products["A"].priority_changed and delta.lines["L1"].support_changed
    assert delta.lines["L2"].presence == "removed" and delta.lines["L2"].capacity == -300
    assert delta.products["D"].fulfillment_pp is None


def test_invalid_allocation_is_not_a_report():
    with pytest.raises(InvalidPlan):
        calculate(freeze(MONTH, 1, example()), (Allocation(D4, "L1", "A", 201),))


def candidate(t, index=-1):
    return {
        "task_id": t["id"],
        "revision": t["revision"],
        "candidate_id": t["state"]["candidate_ids"][index],
    }


def confirm(api, t, turn, replace=False):
    cid = t["state"]["candidate_ids"][-1]
    chosen = advance(api, t, turn, "select", candidate_id=cid)
    saved = advance(
        api,
        chosen,
        turn,
        "confirm",
        candidate_id=cid,
        confirmed=True,
        accept_gap=True,
        accept_replacement=replace,
        review_token=chosen["review_token"],
    )
    return {"plan_id": saved["state"]["plan_id"]}


def report(api, target, baseline=None):
    response = api.post(REPORT, json={"target": target, "baseline": baseline})
    assert response.status_code == 200, response.text
    return response.json()


def test_b04_formal_against_historical_candidate(turn, other_turn):
    # Recreate the standard 300/300/200 lesson inside the temporary workspace only.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE production_demand SET quantity=300 WHERE workspace_id=:w AND code='A'"),
            {"w": "test-" + turn.hex},
        )
    api = login(turn)
    t = comparison(api, turn)
    baseline = candidate(t)
    original = report(api, baseline)
    assert original["kind"] == "TRIAL" and not original["target"]["source"]["simulation"]
    assert original["target"]["source"]["strategies"] == ["priority_first"]
    assert original["delta"] is None and original["baseline"] is None
    same = report(api, baseline, candidate(t, 0))
    assert same["delta"]["products"]["C"]["shortage"] == 100
    path = "/api/v1/inputs/2027-01"
    line = api.get(path).json()["capacity"][0]
    assert api.put(
        path + "/capacity/" + line["id"] + "?revision=1",
        json={"kind": "capacity", "code": "L1", "products": ["A", "B"], "daily_capacity": 250},
    ).is_success
    adjusted = advance(api, t, turn, "adjust_input", input_version=2)
    advance(api, adjusted, turn, "generate", confirmed=True)
    run_pending(t["id"])
    current = api.get(URL + "/" + t["id"]).json()
    formal = confirm(api, current, turn)
    before = counts(t["id"])
    result = report(api, formal, baseline)
    assert result["kind"] == "COMPARISON" and result["baseline"] == original["target"]
    assert result["target"]["source"]["input_version"] == 2
    assert result["target"]["source"]["plan_version"] == 1
    delta = result["delta"]["summary"]
    assert (
        delta["produced"],
        delta["shortage"],
        delta["fulfillment_pp"],
        delta["utilization_pp"],
    ) == (100, -100, 12.5, 0)
    assert result["delta"]["days"]["2027-01-04"]["capacity"] == 50
    assert report(api, formal)["kind"] == "FORMAL"
    assert api.get(URL + "/" + t["id"]).json()["revision"] == current["revision"] + 2
    assert counts(t["id"]) == before
    listed = api.get("/api/v1/reports/sources").json()
    old = next(o for o in listed if o["ref"] == baseline)
    new = next(o for o in listed if o["ref"] == formal)
    assert (old["generation"], old["position"]) == (1, 1)
    assert old["overview"]["daily_capacity"]["L1"] == 200
    assert old["overview"]["gaps"] == {"C": 100}
    assert old["overview"]["produced"] == 700
    assert new["overview"]["daily_capacity"]["L1"] == 250
    assert new["overview"]["produced"] == new["overview"]["demand"] == 800
    assert new["overview"]["shortage"] == 0
    assert len(listed) == 4 and {tuple(sorted(r["ref"].items())) for r in listed} == {
        tuple(sorted(ref.items()))
        for ref in (formal, baseline, candidate(t, 0), candidate(current))
    }
    outsider = login(other_turn)
    assert outsider.get("/api/v1/reports/sources").json() == []
    assert outsider.post(REPORT, json={"target": baseline, "baseline": formal}).status_code == 404
    for ref in (formal, baseline):
        assert outsider.post(REPORT, json={"target": ref}).status_code == 404
    assert (
        api.post(
            REPORT,
            json={
                "target": formal,
                "baseline": {**baseline, "candidate_id": candidate(current)["candidate_id"]},
            },
        ).status_code
        == 409
    )
    assert api.post(REPORT, json={"target": {**baseline, "revision": 999}}).status_code == 404
    assert api.post(REPORT, json={"target": {**baseline, "rows": []}}).status_code == 422
    replacement = confirm(api, comparison(api, turn), turn, True)
    assert report(api, replacement)["target"]["source"]["plan_version"] == 2
    assert report(api, formal)["target"] == result["target"]


def test_private_trial_and_corruption(turn):
    api = login(turn)
    t = finish(api, decide(api, ask(api, turn, "把2027年1月产品A需求改为350件再试算"), "trial"))
    ref = candidate(t)
    listed = api.get("/api/v1/reports/sources").json()
    assert all(r["simulation"] for r in listed) and ref in [r["ref"] for r in listed]
    trial = report(api, ref)["target"]
    overview = next(o["overview"] for o in listed if o["ref"] == ref)
    assert overview["demand"] == trial["indicators"]["summary"]["demand"]
    assert trial["source"]["simulation"] and trial["source"]["input_id"].startswith("trial-")
    assert trial["indicators"]["products"]["A"]["demand"] == 350
    with engine.begin() as c:
        c.execute(
            text(
                """UPDATE planning_candidate SET details='[]' WHERE task_id=:task_id AND id=:candidate_id"""
            ),
            ref,
        )
    damaged = api.get("/api/v1/reports/sources").json()
    assert next(o["overview"] for o in damaged if o["ref"] == ref) is None
    assert api.post(REPORT, json={"target": ref}).status_code == 409
