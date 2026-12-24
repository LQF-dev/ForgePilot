"""Rebuild totals from detail alone. Never rely on a strategy's remaining capacity."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from .inputs import Inputs


@dataclass(frozen=True, order=True)
class Allocation:
    day: date
    line: str
    product: str
    quantity: int


class InvalidPlan(ValueError):
    """A strategy violated a hard constraint."""


@dataclass(frozen=True)
class Metrics:
    produced: int
    shortage: int
    fulfillment_pct: float | None
    utilization_pct: float | None
    daily: dict[date, int]
    spread: int
    quantities: dict[str, int]
    gaps: dict[str, int]
    reasons: dict[str, str]


def validate(data: Inputs, rows: Iterable[Allocation]) -> Metrics:
    limits = {line.code: line for line in data.lines}
    products = {p.code: p for p in data.products}
    daily = dict.fromkeys(data.days, 0)
    quantities = dict.fromkeys(products, 0)
    used: Counter[tuple[date, str]] = Counter()
    seen: set[tuple[date, str, str]] = set()
    for row in rows:
        if (
            not isinstance(row, Allocation)
            or type(row.day) is not date
            or not isinstance(row.line, str)
            or not isinstance(row.product, str)
        ):
            raise InvalidPlan("排程明细的日期、产线或产品格式无效")
        key = (row.day, row.line, row.product)
        if type(row.quantity) is not int or row.quantity < 0:
            raise InvalidPlan(f"{key} 产量必须是非负整数")
        if row.day not in daily:
            raise InvalidPlan(f"{row.day} 非本月开工日")
        if row.line not in limits or row.product not in products:
            raise InvalidPlan(f"{key} 未知产线或产品")
        if key in seen:
            raise InvalidPlan(f"{key} 重复明细")
        seen.add(key)
        line = limits[row.line]
        if row.product not in line.products:
            raise InvalidPlan(f"{row.line} 不支持产品 {row.product}")
        used[row.day, row.line] += row.quantity
        if used[row.day, row.line] > line.daily_capacity:
            raise InvalidPlan(f"{row.day} {row.line} 超出日产能")
        quantities[row.product] += row.quantity
        if quantities[row.product] > products[row.product].quantity:
            raise InvalidPlan(f"{row.product} 超出月需求")
        daily[row.day] += row.quantity
    total = sum(daily.values())
    gaps = {k: p.quantity - quantities[k] for k, p in products.items()}
    reasons = {}
    for k, gap in gaps.items():
        if not gap:
            continue
        eligible = products[k].lines
        if not data.days:
            reason = "本月没有开工日"
        elif not eligible:
            reason = "没有支持该产品且日产能大于零的产线"
        else:
            reason = "本方案中可用产线 " + "、".join(eligible) + " 的容量已用完"
            if any(used[d, l] < limits[l].daily_capacity for l in eligible for d in data.days):
                reason = "可用产线仍有余量，请检查分配"
        reasons[k] = f"{k} 缺 {gap} 件，{reason}"
    return Metrics(
        total,
        data.demand - total,
        round(total * 100 / data.demand, 2) if data.demand else None,
        round(total * 100 / data.capacity, 2) if data.capacity else None,
        daily,
        max(daily.values(), default=0) - min(daily.values(), default=0),
        quantities,
        gaps,
        reasons,
    )
