"""Deterministic integer scheduling. Work in batches, never loop once per unit."""

from collections import Counter
from collections.abc import Callable
from datetime import date

from .inputs import Inputs, Product
from .validation import Allocation, validate

Rows = tuple[Allocation, ...]
RANK = {"high": 0, "medium": 1, "low": 2}


def distribute(quantity: int, free: dict[date, int]) -> dict[date, int]:
    """Equal shares, earliest remainder. Saturate constrained days first."""
    shares = {}
    days = sorted(free, key=lambda d: (free[d], d))
    for i, day in enumerate(days):
        share = quantity // (len(days) - i)
        if free[day] > share:
            # All remaining days can take the quotient plus one.
            base, extra = divmod(quantity, len(days) - i)
            for j, d in enumerate(sorted(days[i:])):
                shares[d] = base + int(j < extra)
            break
        shares[day] = free[day]
        quantity -= free[day]
    return shares


def reserve(current: Product, later: list[Product], left: dict[str, int]) -> Counter[str]:
    # Only reserve spare capacity after securing the current product's full feasible amount.
    spare = max(0, sum(left[line] for line in current.lines) - current.quantity)
    held: Counter[str] = Counter()
    for p in later:
        if not spare:
            break
        if len(p.lines) == 1 and p.lines[0] in current.lines:
            line = p.lines[0]
            amount = min(p.quantity, left[line] - held[line], spare)
            held[line] += amount
            spare -= amount
    return held


def allocate(data: Inputs, *, by_priority: bool) -> Rows:
    free = {line.code: dict.fromkeys(data.days, line.daily_capacity) for line in data.lines}
    left = {k: sum(v.values()) for k, v in free.items()}
    if by_priority:
        order = sorted(data.products, key=lambda p: (RANK[p.priority], p.code))
    else:
        order = sorted(data.products, key=lambda p: (len(p.lines), -p.quantity, p.code))
    rows = []
    for i, p in enumerate(order):
        remaining = p.quantity
        held: Counter[str] = Counter()
        if by_priority and len(p.lines) > 1:
            held = reserve(p, order[i + 1 :], left)
        for line in p.lines:
            if not remaining:
                break
            amount = min(remaining, left[line] - held[line])
            if not amount:
                continue
            for day, q in distribute(amount, free[line]).items():
                if q:
                    rows.append(Allocation(day, line, p.code, q))
                    free[line][day] -= q
            remaining -= amount
            left[line] -= amount
    return tuple(sorted(rows))


def demand_first(data: Inputs) -> Rows:
    return allocate(data, by_priority=False)


def priority_first(data: Inputs) -> Rows:
    return allocate(data, by_priority=True)


def rebalance(data: Inputs, rows: Rows) -> Rows:
    """Propose one batch of same-line transfers, accepting only a smaller plant spread."""
    before = validate(data, rows)
    if before.spread <= 1:
        return rows
    loads: Counter[tuple[str, date]] = Counter()
    quantities = {(r.day, r.line, r.product): r.quantity for r in rows}
    for r in rows:
        loads[r.line, r.day] += r.quantity
    n = len(data.days)
    offset = 0
    for line in data.lines:
        code = line.code
        total = sum(loads[code, d] for d in data.days)
        base, extra = divmod(total, n)
        # Rotate the remainder between lines to avoid concentrating extras on day one.
        delta = {
            d: loads[code, d] - base - int((i - offset) % n < extra)
            for i, d in enumerate(data.days)
        }
        offset = (offset + extra) % n
        deficits = iter(d for d in data.days if delta[d] < 0)
        dest = next(deficits, None)
        for day in data.days:
            if delta[day] <= 0:
                continue
            for product in line.products:
                key = (day, code, product)
                while dest is not None and delta[day] > 0 and quantities.get(key, 0):
                    move = min(quantities[key], delta[day], -delta[dest])
                    quantities[key] -= move
                    target = (dest, code, product)
                    quantities[target] = quantities.get(target, 0) + move
                    delta[day] -= move
                    delta[dest] += move
                    if not delta[dest]:
                        dest = next(deficits, None)
    proposed = tuple(sorted(Allocation(*k, v) for k, v in quantities.items() if v))
    after = validate(data, proposed)
    return (
        proposed if after.quantities == before.quantities and after.spread < before.spread else rows
    )


def balanced(data: Inputs) -> Rows:
    return rebalance(data, demand_first(data))


STRATEGIES: dict[str, Callable[[Inputs], Rows]] = {
    "demand_first": demand_first,
    "priority_first": priority_first,
    "balanced": balanced,
}
