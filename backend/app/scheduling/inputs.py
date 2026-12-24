"""Validate and freeze the four business tables for a single run."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import ValidationError

from app.inputs.schemas import Calendar, Capacity, Demand, Priority


class InputError(ValueError):
    """The supplied tables cannot describe a complete scheduling month."""


@dataclass(frozen=True)
class Product:
    code: str
    quantity: int
    priority: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Line:
    code: str
    daily_capacity: int
    products: tuple[str, ...]


@dataclass(frozen=True)
class Inputs:
    month: str
    version: int
    days: tuple[date, ...]
    products: tuple[Product, ...]
    lines: tuple[Line, ...]

    @property
    def demand(self) -> int:
        return sum(p.quantity for p in self.products)

    @property
    def capacity(self) -> int:
        return len(self.days) * sum(line.daily_capacity for line in self.lines)


def freeze(month: str, version: int, tables: dict[str, Any]) -> Inputs:
    try:
        first = date.fromisoformat(month + "-01")
    except (ValueError, TypeError) as exc:
        raise InputError("月份应为 YYYY-MM") from exc
    if first.isoformat()[:7] != month or type(version) is not int or version < 1:
        raise InputError("月份或输入版本无效")
    demand: dict[str, int] = {}
    priorities: dict[str, str] = {}
    lines: dict[str, Line] = {}
    calendar: dict[date, bool] = {}
    for kind, schema in (
        ("demand", Demand),
        ("capacity", Capacity),
        ("priority", Priority),
        ("calendar", Calendar),
    ):
        rows = tables.get(kind)
        if not isinstance(rows, list) or not rows:
            raise InputError(f"{kind} 缺少数据，请先补齐该表")
        seen: set[str] = set()
        for n, row in enumerate(rows, 1):
            prefix = f"{kind} 第 {n} 行"
            if not isinstance(row, dict):
                raise InputError(f"{prefix} 格式错误")
            if "month" in row and str(row["month"]) not in {month, first.isoformat()}:
                raise InputError(f"{prefix} month 与目标月份不符")
            # Only copy business fields; live rows contain dates, JSON history contains strings.
            values = {k: row[k] for k in schema.model_fields if k in row and k != "kind"}
            if type(values.get("work_date")) is date:
                values["work_date"] = values["work_date"].isoformat()
            try:
                item = schema.model_validate({"kind": kind, **values})
            except ValidationError as exc:
                field = ".".join(map(str, exc.errors()[0]["loc"]))
                hint = {
                    "quantity": "需求量应为非负整数",
                    "daily_capacity": "日产能应为非负整数",
                    "priority": "优先级应为 high、medium 或 low",
                    "products": "请填写至少一个有效产品编号且不要重复",
                    "is_working": "请明确填写开工或休息",
                    "work_date": "请填写有效日期 YYYY-MM-DD",
                }.get(field.split(".")[0], "请填写有效编号")
                raise InputError(f"{prefix} {field} 缺失或无效，{hint}") from exc
            key = str(item.work_date) if isinstance(item, Calendar) else item.code
            if key in seen:
                raise InputError(f"{prefix} 重复记录 {key}")
            seen.add(key)
            if isinstance(item, Demand):
                demand[key] = item.quantity
            elif isinstance(item, Priority):
                priorities[key] = item.priority
            elif isinstance(item, Capacity):
                lines[key] = Line(key, item.daily_capacity, tuple(sorted(item.products)))
            elif isinstance(item, Calendar):
                if item.work_date.replace(day=1) != first:
                    raise InputError(f"{prefix} work_date {key} 不在目标月份内")
                calendar[item.work_date] = item.is_working

    for day in range(1, monthrange(first.year, first.month)[1] + 1):
        d = first.replace(day=day)
        if d not in calendar:
            raise InputError(f"calendar.work_date 缺少 {d}，请明确开工或休息")
    if missing := demand.keys() - priorities.keys():
        raise InputError(f"priority 缺少产品 {sorted(missing)} 的优先级")
    if extra := priorities.keys() - demand.keys():
        raise InputError(f"priority 存在未知产品 {sorted(extra)}")
    options: dict[str, list[str]] = {k: [] for k in demand}
    for code in sorted(lines):
        for product in lines[code].products:
            if product not in demand:
                raise InputError(f"capacity.{code}.products 存在未知产品 {product}")
            if lines[code].daily_capacity:
                options[product].append(code)
    products = tuple(
        Product(k, demand[k], priorities[k], tuple(options[k])) for k in sorted(demand)
    )
    return Inputs(
        month,
        version,
        tuple(sorted(d for d in calendar if calendar[d])),
        products,
        tuple(lines[k] for k in sorted(lines)),
    )
