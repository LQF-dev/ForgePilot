"""One allowlist drives both provider schemas and local dispatch."""

from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.inputs.schemas import Kind

Code = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
]


class Month(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    month: str = Field(
        pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$",
        description="用户明确指定或上下文已确认的月份，YYYY-MM。未知时先询问。",
    )


class Product(Month):
    product: Code | None = Field(default=None, description="可选产品编号，如 A。省略查全部。")


class Capacity(Product):
    line: Code | None = Field(default=None, description="可选产线编号，如 L1。")


class Calendar(Month):
    day: int | None = Field(
        default=None, ge=1, le=31, description="可选，当月第几日。省略返回整月日历。"
    )


class DemandChange(Month):
    code: Code
    quantity: int = Field(ge=0, le=2147483647)
    expected: int | None = Field(default=None, description="用户明确指定的原需求，未指定请省略")


class CapacityChange(Month):
    code: Code
    daily_capacity: int | None = Field(default=None, ge=0, le=2147483647)
    products: list[Code] | None = Field(
        default=None, min_length=1, max_length=100, description="仅在明确替换支持产品时传完整列表"
    )
    expected: int | None = Field(default=None, description="用户明确指定的原日产能，未指定请省略")


class CalendarChange(Month):
    work_date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    is_working: bool


class PriorityChange(Month):
    code: Code
    priority: Literal["high", "medium", "low"]


@dataclass(frozen=True)
class Tool:
    kind: Kind
    description: str
    schema: type[Month]


REGISTRY = {
    "query_production_demand": Tool("demand", "查生产需求数量（件），按月或产品汇总。", Product),
    "query_production_capacity": Tool(
        "capacity", "查产线日产能和支持产品。算月产能还需查询工作日历。", Capacity
    ),
    "query_working_calendar": Tool("calendar", "查工作日、休息日和未配置日期。", Calendar),
    "query_product_priority": Tool("priority", "查产品优先级（高、中、低）。", Product),
}


PREVIEWS = {
    "preview_demand_change": Tool(
        "demand", "预览修改已有产品需求。code 是产品编号，quantity 是目标件数。", DemandChange
    ),
    "preview_capacity_change": Tool(
        "capacity",
        "预览修改已有产线。code 是产线编号，daily_capacity 是目标日产能。",
        CapacityChange,
    ),
    "preview_calendar_change": Tool(
        "calendar", "预览修改已有日历日期。开工为 true，休息为 false。", CalendarChange
    ),
    "preview_priority_change": Tool(
        "priority",
        "预览修改已有产品优先级。code 是产品编号，高/中/低对应 high/medium/low。",
        PriorityChange,
    ),
}


def definitions(claude: bool = False, *, writable: bool = False) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for name, tool in REGISTRY.items():
        schema = tool.schema.model_json_schema()
        # Optional arguments can be omitted. Keep provider schemas simple.
        for item in schema["properties"].values():
            if "anyOf" in item:
                item.update(item.pop("anyOf")[0])
                item.pop("default", None)
        spec = {"name": name, "description": tool.description}
        if claude:
            result.append({**spec, "input_schema": schema})
        else:
            result.append({"type": "function", "function": {**spec, "parameters": schema}})
    return result
