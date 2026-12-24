"""Quantities are integers. Round percentages only after calculating the final ratio or difference."""

from collections import Counter
from fractions import Fraction

from app.scheduling.inputs import Inputs
from app.scheduling.validation import Allocation, InvalidPlan, validate

from .models import (
    Delivery,
    Differences,
    Indicators,
    LineDelta,
    LineLoad,
    Load,
    LoadDelta,
    Presence,
    ProductDelta,
    Summary,
    SummaryDelta,
)


def percent(value: int, total: int) -> float | None:
    return float(round(Fraction(100 * value, total), 2)) if total else None


def points(before: int, base: int, after: int, total: int) -> float | None:
    if not base or not total:
        return None
    return float(round(100 * (Fraction(after, total) - Fraction(before, base)), 2))


def load(capacity: int, produced: int) -> Load:
    return Load(capacity, produced, capacity - produced, percent(produced, capacity))


def calculate(data: Inputs, rows: tuple[Allocation, ...]) -> Indicators:
    checked = validate(data, rows)
    produced = checked.produced
    count = len(data.days)
    summary = Summary(
        count,
        data.demand,
        data.capacity,
        produced,
        checked.shortage,
        data.capacity - produced,
        percent(produced, data.demand),
        percent(produced, data.capacity),
        checked.spread,
    )
    products = {}
    for product in data.products:
        code = product.code
        qty = checked.quantities[code]
        products[code] = Delivery(
            product.priority,
            product.quantity,
            qty,
            checked.gaps[code],
            percent(qty, product.quantity),
            checked.reasons.get(code),
        )

    by_line: Counter[str] = Counter()
    for row in rows:
        by_line[row.line] += row.quantity
    lines = {}
    for line in data.lines:
        cap = count * line.daily_capacity
        qty = by_line[line.code]
        lines[line.code] = LineLoad(
            cap, qty, cap - qty, percent(qty, cap), line.daily_capacity, line.products
        )
    capacity_per_day = sum(line.daily_capacity for line in data.lines)
    days = {d: load(capacity_per_day, quantity) for d, quantity in checked.daily.items()}
    if not (
        sum(p.produced for p in products.values())
        == sum(l.produced for l in lines.values())
        == sum(d.produced for d in days.values())
        == produced
        and sum(p.shortage for p in products.values()) == checked.shortage
        and sum(l.capacity for l in lines.values())
        == sum(d.capacity for d in days.values())
        == data.capacity
    ):
        raise InvalidPlan("报告汇总与排程明细不一致")
    return Indicators(summary, products, lines, days)


def presence(old: object | None, new: object | None) -> Presence:
    if old is None:
        return "added"
    if new is None:
        return "removed"
    return "both"


def load_change(before: Load | None, after: Load | None) -> LoadDelta:
    a = before or load(0, 0)
    b = after or load(0, 0)
    return LoadDelta(
        presence(before, after),
        b.capacity - a.capacity,
        b.produced - a.produced,
        b.remaining - a.remaining,
        points(a.produced, a.capacity, b.produced, b.capacity),
    )


def compare(before: Indicators, after: Indicators) -> Differences:
    """Align by business key, treating missing quantities as zero, never missing rates."""
    a, b = before.summary, after.summary
    summary = SummaryDelta(
        b.working_days - a.working_days,
        b.demand - a.demand,
        b.capacity - a.capacity,
        b.produced - a.produced,
        b.shortage - a.shortage,
        b.remaining - a.remaining,
        points(a.produced, a.demand, b.produced, b.demand),
        points(a.produced, a.capacity, b.produced, b.capacity),
        b.spread - a.spread,
    )
    products = {}
    empty = Delivery("", 0, 0, 0, None, None)
    for code in sorted(before.products.keys() | after.products.keys()):
        old, new = before.products.get(code), after.products.get(code)
        x, y = old or empty, new or empty
        products[code] = ProductDelta(
            presence(old, new),
            y.demand - x.demand,
            y.produced - x.produced,
            y.shortage - x.shortage,
            points(x.produced, x.demand, y.produced, y.demand),
            old is not None and new is not None and x.priority != y.priority,
        )
    lines = {}
    for code in sorted(before.lines.keys() | after.lines.keys()):
        left, right = before.lines.get(code), after.lines.get(code)
        change = load_change(left, right)
        lines[code] = LineDelta(
            change.presence,
            change.capacity,
            change.produced,
            change.remaining,
            change.utilization_pp,
            (right.daily_capacity if right else 0) - (left.daily_capacity if left else 0),
            left is not None
            and right is not None
            and left.supported_products != right.supported_products,
        )
    days = {
        d: load_change(before.days.get(d), after.days.get(d))
        for d in sorted(before.days.keys() | after.days.keys())
    }
    return Differences(summary, products, lines, days)
