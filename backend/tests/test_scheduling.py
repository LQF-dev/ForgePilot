"""B02, B05, B06, B07 and reproducibility of the monthly scheduling engine."""

from datetime import date
from random import Random

import pytest

from app.scheduling.demo import example
from app.scheduling.engine import schedule
from app.scheduling.inputs import InputError, freeze
from app.scheduling.strategies import STRATEGIES, distribute, rebalance
from app.scheduling.validation import Allocation, InvalidPlan, validate

MONTH = "2027-01"
D4 = date(2027, 1, 4)
D5 = date(2027, 1, 5)


def test_v1_exact_daily_allocations():
    data = freeze(MONTH, 1, example())
    run = schedule(data)
    assert (run.demand, run.capacity, run.working_days) == (800, 700, 2)
    a, b = run.candidates
    assert a.strategies == ["demand_first", "balanced"]
    assert b.strategies == ["priority_first"]
    for candidate, l2_b, short in [(a, 50, "B"), (b, 100, "C")]:
        assert candidate.rows == tuple(
            Allocation(d, l, p, q)
            for d in (D4, D5)
            for l, p, q in (
                ("L1", "A", 150),
                ("L1", "B", 50),
                ("L2", "B", l2_b),
                ("L2", "C", 150 - l2_b),
            )
        )
        m = candidate.metrics
        assert m.gaps[short] == m.shortage == 100
        assert set(m.reasons) == {short}
        assert (m.fulfillment_pct, m.utilization_pct, m.spread) == (87.5, 100, 0)
        assert m.daily == {D4: 350, D5: 350}


def test_v2_merged():
    run = schedule(freeze(MONTH, 2, example(250)))
    (c,) = run.candidates
    assert c.strategies == list(STRATEGIES)
    assert c.metrics.produced == run.capacity == run.demand == 800
    assert c.metrics.quantities == {"A": 300, "B": 300, "C": 200}
    assert c.metrics.reasons == {}
    assert c.metrics.daily == {D4: 400, D5: 400}


def test_deterministic_and_immutable():
    tables = example()
    data = freeze(MONTH, 1, tables)
    for table in tables.values():
        table.reverse()
    assert schedule(freeze(MONTH, 1, tables)) == schedule(data)
    tables["capacity"][0]["products"].clear()
    assert data.lines[1].products == ("B", "C")
    assert schedule(data, ("priority_first",)).candidates[0].metrics.gaps["C"] == 100


@pytest.mark.parametrize("names", [(), ("bad",), ("balanced", "balanced")])
def test_bad_selection(names):
    with pytest.raises(InputError):
        schedule(freeze(MONTH, 1, example()), names)


def test_algorithm_version():
    with pytest.raises(InputError):
        schedule(freeze(MONTH, 1, example()), algorithm_version="experimental")


@pytest.mark.parametrize("kind", ["calendar", "priority", "capacity", "demand"])
def test_missing_or_duplicate(kind):
    tables = example()
    tables[kind].append(tables[kind][0])
    with pytest.raises(InputError, match="重复"):
        freeze(MONTH, 1, tables)
    del tables[kind]
    with pytest.raises(InputError, match=kind):
        freeze(MONTH, 1, tables)


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("capacity", "daily_capacity", -1),
        ("demand", "quantity", True),
        ("demand", "quantity", 0.5),
        ("capacity", "products", ["A", "a"]),
        ("capacity", "products", ["Z"]),
        ("priority", "priority", "urgent"),
        ("calendar", "is_working", 1),
        ("calendar", "work_date", "2027-02-01"),
        ("calendar", "work_date", "2027-01-32"),
        ("demand", "month", "2027-02-01"),
    ],
)
def test_invalid_fields(kind, field, value):
    tables = example()
    tables[kind][0][field] = value
    with pytest.raises(InputError, match=field):
        freeze(MONTH, 1, tables)


def test_gaps_in_input():
    tables = example()
    tables["calendar"].pop()
    with pytest.raises(InputError, match="2027-01-31"):
        freeze(MONTH, 1, tables)
    tables = example()
    tables["priority"].pop()
    with pytest.raises(InputError, match="缺少产品"):
        freeze(MONTH, 1, tables)
    tables = example()
    tables["priority"][0]["code"] = "Z"
    tables["demand"].pop(0)
    with pytest.raises(InputError, match="未知产品"):
        freeze(MONTH, 1, tables)


@pytest.mark.parametrize(
    ("table", "key", "message"),
    [
        ("calendar", "is_working", "开工日"),
        ("capacity", "daily_capacity", "可用产能"),
        ("demand", "quantity", "无需排程"),
    ],
)
def test_empty(table, key, message):
    tables = example()
    for item in tables[table]:
        item[key] = False if key == "is_working" else 0
    run = schedule(freeze(MONTH, 1, tables))
    assert not run.candidates and message in run.message
    assert run.empty_metrics.produced == 0
    if table == "demand":
        assert run.empty_metrics.fulfillment_pct is None
    else:
        assert run.empty_metrics.utilization_pct is None


def test_unserved_product_does_not_consume_other_lines():
    tables = example()
    tables["capacity"][1]["products"] = ["B"]
    run = schedule(freeze(MONTH, 1, tables))
    for c in run.candidates:
        assert "没有支持" in c.metrics.reasons["C"] and c.metrics.gaps["C"] == 200
        assert c.metrics.produced == 600


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        ([(date(2027, 1, 3), "L1", "A", 1)], "开工日"),
        ([(D4, "L1", "C", 1)], "不支持"),
        ([(D4, "L1", "A", 170), (D4, "L1", "B", 31)], "日产能"),
        ([(D4, "L1", "B", 200), (D5, "L2", "B", 101)], "月需求"),
        ([(D4, "L1", "A", -3)], "非负整数"),
        ([(D4, "L1", "A", 0.5)], "非负整数"),
        ([(D4, "L1", "A", True)], "非负整数"),
        ([(D4, "L9", "A", 1)], "未知"),
        ([(D4, "L1", "Z", 1)], "未知"),
        ([(D4, "L1", "A", 10)] * 2, "重复"),
    ],
)
def test_independent_checks(bad, reason):
    with pytest.raises(InvalidPlan, match=reason):
        validate(freeze(MONTH, 1, example()), [Allocation(*row) for row in bad])


def test_reject_only_illegal_candidate(monkeypatch):
    monkeypatch.setitem(STRATEGIES, "priority_first", lambda data: (Allocation(D4, "L1", "C", 1),))
    data = freeze(MONTH, 1, example())
    result = schedule(data)
    assert list(result.rejected) == ["priority_first"]
    assert result.candidates[0].strategies == ["demand_first", "balanced"]
    assert not schedule(data, ("priority_first",)).candidates


def test_balance_one_line():
    tables = example()
    tables["capacity"] = [{"code": "L1", "products": ["A"], "daily_capacity": 200}]
    tables["demand"] = [{"code": "A", "quantity": 200}]
    tables["priority"] = tables["priority"][:1]
    data = freeze(MONTH, 1, tables)
    rows = (Allocation(D4, "L1", "A", 200),)
    assert validate(data, rows).spread == 200
    new = rebalance(data, rows)
    assert new == tuple(Allocation(day, "L1", "A", 100) for day in data.days)
    assert validate(data, new).spread == 0


def test_balance_rotates_odd_remainders():
    tables = example()
    for product, q in zip(tables["demand"], [101, 0, 101], strict=True):
        product["quantity"] = q
    data = freeze(MONTH, 1, tables)
    a, b = schedule(data, ("demand_first", "balanced")).candidates
    assert a.metrics.daily == {D4: 102, D5: 100}
    assert b.metrics.daily == {D4: 101, D5: 101}
    assert b.metrics.quantities == a.metrics.quantities
    assert distribute(7, {D5: 20, D4: 20}) == {D4: 4, D5: 3}
    assert distribute(7, {D5: 20, D4: 1}) == {D4: 1, D5: 6}


def test_reservation_never_lowers_high_priority_output():
    tables = example()
    tables["demand"][1]["quantity"] = 650
    (c,) = schedule(freeze(MONTH, 1, tables), ("priority_first",)).candidates
    assert c.metrics.quantities == {"A": 50, "B": 650, "C": 0}


def test_many_small_cases_preserve_totals():
    rng = Random(41)
    for _ in range(100):
        tables = example()
        for row in tables["demand"]:
            row["quantity"] = rng.randint(1, 500)
        for row in tables["capacity"]:
            row["daily_capacity"] = rng.randint(1, 120)
        for row in tables["calendar"][:8]:
            row["is_working"] = rng.choice([True, False])
        tables["calendar"][0]["is_working"] = True
        data = freeze(MONTH, 1, tables)
        result = schedule(data)
        assert not result.rejected
        plans = {s: c for c in result.candidates for s in c.strategies}
        a, b = plans["demand_first"], plans["balanced"]
        assert b.metrics.spread <= min(a.metrics.spread, 1)
        assert a.metrics.quantities == b.metrics.quantities
        for c in result.candidates:
            assert c.metrics.produced == sum(r.quantity for r in c.rows) <= data.capacity
            assert c.metrics.shortage == sum(c.metrics.gaps.values())
            assert all(x >= 0 for x in c.metrics.gaps.values())
