"""Authenticated live and historical snapshots from the isolated test workspace."""

from test_navigation import login

URL = "/api/v1/scheduling/preview"
BASE = "/api/v1/inputs/2027-01"
BODY = {"month": "2027-01", "input_version": 1}


def test_snapshot_versions_and_isolation(turn, other_turn):
    api = login(turn)
    before = api.get(BASE).json()
    first = api.post(URL, json=BODY)
    assert first.status_code == 200
    assert first.json()["demand"] == 973
    assert first.json()["candidates"][0]["metrics"]["daily"]["2027-01-04"] == 350
    assert api.get(BASE).json() == before
    row = before["capacity"][0]
    updated = api.put(
        f"{BASE}/capacity/{row['id']}?revision=1",
        json={"kind": "capacity", "code": "L1", "products": ["A", "B"], "daily_capacity": 250},
    )
    assert updated.is_success
    assert api.post(URL, json=BODY).json() == first.json()
    body = {**BODY, "input_version": 2, "strategies": ["priority_first"]}
    latest = api.post(URL, json=body).json()
    assert latest["capacity"] == 800 and latest["candidates"][0]["strategies"] == ["priority_first"]
    assert login(other_turn).post(URL, json=body).status_code == 404


def test_invalid_requests(turn):
    api = login(turn)
    for args in [
        {"strategies": ["save"]},
        {"input_version": 0},
        {"workspace_id": "demo"},
        {"month": "2027-13"},
        {"algorithm_version": "2"},
    ]:
        assert api.post(URL, json={**BODY, **args}).status_code == 422
    assert api.post(URL, json={**BODY, "month": "2027-02"}).status_code == 422
    api.cookies.clear()
    assert api.post(URL, json=BODY).status_code == 401
