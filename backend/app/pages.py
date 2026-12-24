"""Page registry and server-verified, per-turn view of the user's saved data."""

import re
from typing import Any, Literal

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.inputs.schemas import Kind
from app.inputs.service import scope, snapshot
from app.inputs.versions import current, lock_space


def page(name: str, title: str, key: str, fields: dict[str, str]) -> dict[str, Any]:
    return {
        "id": name,
        "title": title,
        "key": key,
        "fields": fields,
        "actions": ["view", "filter", "select", "edit", "history"],
        "route": "#inputs",
        "field_types": {
            k: {
                "daily_capacity": "integer",
                "quantity": "integer",
                "products": "list",
                "is_working": "boolean",
                "work_date": "date",
                "priority": "enum",
            }.get(k, "string")
            for k in fields
        },
        "editable": [k for k in fields if k != key],
    }


PAGES = {
    "demand": page(
        "production_demand", "生产需求", "code", {"code": "产品编号", "quantity": "需求量"}
    ),
    "capacity": page(
        "production_capacity",
        "生产能力",
        "code",
        {"code": "产线编号", "daily_capacity": "日产能", "products": "支持产品"},
    ),
    "calendar": page(
        "working_calendar", "工作日历", "work_date", {"work_date": "日期", "is_working": "工作状态"}
    ),
    "priority": page(
        "product_priority", "产品优先级", "code", {"code": "产品编号", "priority": "优先级"}
    ),
}


class PageContext(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    kind: Kind
    month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    version: int = Field(ge=1, le=2147483647)
    row_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    form: Literal["closed", "create", "edit", "delete"] = "closed"
    dirty: bool = False


def resolve(conn: Connection, user: str, ctx: PageContext) -> dict[str, Any]:
    params = scope(conn, user, ctx.month)
    lock_space(conn, params)
    latest = current(conn, params)
    historical = ctx.version != latest
    if historical and ctx.form != "closed":
        raise HTTPException(409, "页面版本已变化，请保留编辑内容并核对最新版本")
    if (
        (ctx.form in ("edit", "delete") and not ctx.row_id)
        or (ctx.form == "create" and ctx.row_id)
        or (ctx.dirty and ctx.form not in ("create", "edit"))
    ):
        raise HTTPException(422, "表单状态与选中记录不一致")
    if ctx.version > latest:
        raise HTTPException(409, "页面版本不存在，请刷新")
    spec = PAGES[ctx.kind]
    record = None
    if ctx.row_id:
        data = conn.scalar(
            text("""SELECT snapshot FROM input_version
            WHERE workspace_id=:workspace_id AND month=:month AND version=:v"""),
            {**params, "v": ctx.version},
        )
        if data is None and latest == ctx.version == 1:
            data = jsonable_encoder(snapshot(conn, params))
        row = next((r for r in (data or {}).get(ctx.kind, []) if r["id"] == ctx.row_id), None)
        if not row:
            raise HTTPException(409, "当前版本中找不到选中记录，请重新选择")
        record = {k: row[k] for k in spec["fields"]}
    return {**ctx.model_dump(), "title": spec["title"], "historical": historical, "record": record}


def public(ctx: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ctx.items() if k != "row_id"}


def describe(ctx: dict[str, Any]) -> str:
    mode = "历史只读" if ctx["historical"] else "发送时的当前版本"
    out = f"{ctx['month']} · {ctx['title']} · v{ctx['version']}（{mode}）。"
    row = ctx["record"]
    if row:
        labels = PAGES[ctx["kind"]]["fields"]
        values = {"high": "高", "medium": "中", "low": "低"}
        parts = []
        for k, label in labels.items():
            v = row[k]
            if k == "priority":
                v = values[v]
            if k == "is_working":
                v = "开工" if v else "休息"
            if isinstance(v, list):
                v = "、".join(v)
            parts.append(f"{label} {v}")
        out += "已选记录的保存值为" + "，".join(parts) + "。"
    else:
        out += "当前未选中记录。"
    out += {"edit": "正在编辑。", "create": "正在新增。", "delete": "正在确认删除。", "closed": ""}[
        ctx["form"]
    ]
    return out + ("有未保存的修改，未读取输入框内容。" if ctx["dirty"] else "没有未保存的修改。")


def context_reply(question: str, ctx: dict[str, Any]) -> str | None:
    if (
        re.search(
            "这条产线|这条生产线|这个产品|这一天|当前产线|当前产品|当前记录|这条数据", question
        )
        and not ctx["record"]
    ):
        return "尚未选中记录，请点击业务表中的具体行，或在问题中写明编号或日期。"
    if (
        re.search(r"改为|改到|改成|修改|调整|调到|设为|删除|新增|保存为|更新", question)
        and "未保存" not in question
    ):
        if ctx["historical"] or ctx["form"] != "closed":
            return "当前为历史版本或表单已打开，请先返回当前版本并结束表单操作，再提出修改。"
        if re.search("这个|这条|当前选中", question):
            return describe(ctx) + "请明确要修改的编号、字段和目标值。"
        return None
    if re.search(
        r"当前页面|当前页签|哪个页面|什么页面|在哪个页|选中|这条记录|未保存|当前表单|页面上下文|我在哪|当前月份|哪个月|当前版本|这个月是几月|正在编辑|在哪个模块|在看什么|当前在哪",
        question,
    ) and not re.search("合计|分析|对比|比较|为什么|建议|计算|查询全部|调用工具", question):
        return describe(ctx)
    return None
