"""An edit action prepares one form. A separate user review creates an immutable input draft."""

import re
from datetime import date
from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.inputs.drafts import FIELDS, adapter, card, preview
from app.inputs.schemas import Amount, Kind, Record
from app.inputs.service import TABLES, scope
from app.inputs.versions import current, lock_space
from app.pages import PAGES


class Edit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    kind: Kind
    month: str = Field(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")
    target: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}$")
    quantity: Amount | None = None
    daily_capacity: Amount | None = None
    products: list[str] | None = Field(default=None, min_length=1, max_length=100)
    is_working: bool | None = None
    priority: Literal["high", "medium", "low"] | None = None
    expected: Amount | None = None


def intent(q: str) -> bool:
    return bool(
        re.search(
            "预填|填写|填入|填成|填为|填上|帮我填|编辑窗口|编辑框|编辑表单|编辑页面|打开.*编辑|打开.*表单|打开.*弹窗|编辑.*窗口|^编辑",
            q,
        )
        and not re.search("如何|怎么|正在编辑|是否|为什么|有没有|我在编辑", q)
    )


def selection(ctx: dict[str, Any] | None) -> str | None:
    if ctx and ctx.get("record"):
        return str(ctx["record"][PAGES[ctx["kind"]]["key"]])
    return None


def offline(q: str, month: str, ctx: dict[str, Any] | None) -> dict[str, Any]:
    body = re.sub(r"\s+", "", q.upper())
    body = re.sub(r"\d{4}年\d{1,2}月", "", body)
    body = re.sub(r"^AI[，,]?", "", body)
    if len(re.findall(r"(?<!\d)\d{1,2}(?:号|日(?!产))", body)) > 1:
        raise ValueError("请一次只指定一个日期。")
    kinds = [
        k
        for k, pattern in {
            "demand": "需求|订单",
            "capacity": "产能|生产能力|产线|生产线|支持产品",
            "priority": "优先",
            "calendar": "日历|开工|休息|工作日",
        }.items()
        if re.search(pattern, body)
    ]
    day = re.search(r"(?<!\d)(\d{1,2})(?:号|日(?!产))", body) or re.search(
        r"\d{4}[-./]\d{1,2}[-./](\d{1,2})", body
    )
    fields: dict[str, Any] = {}
    products = re.search(
        r"支持产品(?:列表)?(?:预填|填写|改|设|替换|填)?(?:为|成|到|入)?[:：]?([A-Z0-9_-]+(?:[,，、][A-Z0-9_-]+)*)",
        body,
    )
    if products:
        fields["products"] = re.split("[，、,]", products[1])
        body = body[: products.start(1)] + body[products.end(1) :]
    codes = list(dict.fromkeys(re.findall(r"[A-Z][A-Z0-9_-]*", body)))
    if not codes and (m := re.search(r"(?:产品|产线|编号)(\d+)", body)):
        codes = [m[1]]
    if len(codes) > 1 or len(kinds) > 1:
        raise ValueError("请一次只编辑一条记录。")
    target = f"{month}-{int(day[1]):02}" if day else codes[0] if codes else selection(ctx)
    kind = (
        kinds[0]
        if kinds
        else "calendar"
        if day
        else "capacity"
        if target and re.fullmatch(r"L\d+", target)
        else (ctx or {}).get("kind")
    )
    if not kind or not target:
        raise ValueError("请指定页签、编号或日期，例如「打开2027年1月L1的编辑窗口」。")
    if kind in ("capacity", "demand"):
        if old := re.search(r"从(\d+)件?", body):
            fields["expected"] = int(old[1])
        # “预填 L1 为 250” and “L1 预填为 250” describe the same edit.
        if target:
            body = re.sub(
                r"(预填|填写)(?:产品|产线)?" + re.escape(target) + r"(?=为|成|到)", r"\1", body
            )
        if amount := re.search(
            r"(?:预填|填写|填入|填成|填为|填上|改为|改成|调整到|调到|设为|设置为|填|需求量?|日产能)(?:为|成|到|入)?[:：]?(\d+)(?![\d.年月日/-])",
            body,
        ):
            fields["quantity" if kind == "demand" else "daily_capacity"] = int(amount[1])
    elif kind == "calendar":
        flags = re.findall("开工|休息|工作日(?!历)", body)
        if flags:
            fields["is_working"] = flags[-1] != "休息"
    elif kind == "priority" and (
        level := re.search(
            "(?:填|选|设置|设|改|调整|优先级)(?:为|成|到|入)?[:：]?([高中低])",
            body.replace("填写", "填").replace("选择", "选"),
        )
    ):
        fields["priority"] = {"高": "high", "中": "medium", "低": "low"}[level[1]]
    return {"kind": kind, "month": month, "target": target, **fields}


def validate(raw: Any, q: str, month: str, ctx: dict[str, Any] | None) -> Edit:
    cmd = Edit.model_validate(raw)
    cmd.target = cmd.target.upper()
    if cmd.month != month:
        raise ValueError("请核对月份。")
    if len(re.findall(r"(?<!\d)\d{1,2}\s*(?:号|日(?!产))", q)) > 1:
        raise ValueError("请一次只指定一个日期。")
    if cmd.kind == "calendar":
        d = date.fromisoformat(cmd.target)
        if not cmd.target.startswith(month + "-") or d.isoformat() != cmd.target:
            raise ValueError("请核对日期。")
        explicit = bool(
            re.search(rf"(?<!\d)0?{d.day}\s*[日号]|\d{{4}}[-./]\d{{1,2}}[-./]0?{d.day}(?!\d)", q)
        )
    else:
        explicit = bool(
            re.search("(?<![A-Z0-9_-])" + re.escape(cmd.target) + "(?![A-Z0-9_-])", q.upper())
        )
    if not explicit and not (
        ctx
        and ctx["kind"] == cmd.kind
        and selection(ctx) == cmd.target
        and month == ctx["month"]
        and re.search("这条|这一条|这行|这一行|这个|选中|当前|它|该条|该记录", q)
    ):
        raise ValueError("请明确要编辑的记录。")
    values = cmd.model_dump(exclude_none=True, exclude={"kind", "month", "target", "expected"})
    if re.search("产品优先级|优先级", q) and cmd.kind != "priority":
        raise ValueError("请核对产品优先级页签。")
    if re.search("需求", q) and cmd.kind != "demand":
        raise ValueError("请核对生产需求页签。")
    if re.search("产能|生产能力|生产线|产线|支持产品", q) and cmd.kind != "capacity":
        raise ValueError("请核对生产能力页签。")
    if not set(values).issubset(PAGES[cmd.kind]["editable"]):
        raise ValueError("请核对当前页面可编辑的字段。")
    if not values and re.search("填|改为|改成|调整到|设为", q):
        raise ValueError("请明确要填写的字段和新值。")
    if values and not re.search("填|改为|改成|调整到|设为|设置为|调到|替换|选择", q):
        raise ValueError("请明确是否需要预填。")
    if old := re.search(r"从\s*(\d+)", q):
        cmd.expected = int(old[1])
    if cmd.expected is not None and cmd.kind not in ("capacity", "demand"):
        raise ValueError("请核对原值。")
    numeric_text = re.sub(r"从\s*\d+|\d{4}[-./年]\d{1,2}月?", "", q)
    for key in ("quantity", "daily_capacity"):
        if key in values and not re.search(
            rf"(?<![A-Za-z0-9.负-]){values[key]}(?![0-9.年月日])", numeric_text
        ):
            raise ValueError("请明确填写非负整数。")
    if cmd.priority and {"high": "高", "medium": "中", "low": "低"}[cmd.priority] not in q:
        raise ValueError("请明确优先级为高、中或低。")
    if cmd.is_working is not None and not re.search(
        "开工|工作日(?!历)" if cmd.is_working else "休息", q
    ):
        raise ValueError("请明确是开工还是休息。")
    if cmd.products and any(
        not re.search(r"(?<![A-Z0-9_-])" + re.escape(p.upper()) + r"(?![A-Z0-9_-])", q.upper())
        for p in cmd.products
    ):
        raise ValueError("请明确完整的支持产品列表。")
    if cmd.products and "支持" not in q:
        raise ValueError("请明确要替换的支持产品。")
    return cmd


def prepare(conn: Connection, tid: UUID, cmd: Edit) -> dict[str, Any]:
    owner, ctx = conn.execute(
        text("""SELECT c.owner_id,t.page_context FROM chat_turn t
       JOIN conversation c ON c.id=t.conversation_id WHERE t.id=:tid"""),
        {"tid": tid},
    ).one()
    from app.rbac import require

    require(conn, owner, "inputs.write")
    params = scope(conn, str(owner), cmd.month)
    lock_space(conn, params)
    version = current(conn, params)
    if ctx and (
        ctx["historical"]
        or ctx["form"] != "closed"
        or (ctx["month"] == cmd.month and ctx["version"] != version)
    ):
        raise ValueError("请先关闭表单并返回最新版本。")
    key = PAGES[cmd.kind]["key"]
    row = (
        conn.execute(
            text(f"""SELECT * FROM {TABLES[cmd.kind]} WHERE workspace_id=:workspace_id
       AND month=:month AND {key}=:target"""),
            {
                **params,
                "target": date.fromisoformat(cmd.target) if cmd.kind == "calendar" else cmd.target,
            },
        )
        .mappings()
        .first()
    )
    if not row:
        raise ValueError("请核对月份和编号，未找到对应记录。")
    if cmd.expected is not None and cmd.expected != row[FIELDS[cmd.kind][0]]:
        raise ValueError("请重新查询，实际数据与指定原值不符。")
    patch = cmd.model_dump(exclude_none=True, include=set(FIELDS[cmd.kind]))
    old = {field: row[field] for field in FIELDS[cmd.kind]}
    normalized = adapter.validate_python(
        {"kind": cmd.kind, key: cmd.target, **old, **patch}
    ).model_dump()
    if patch and all(old[k] == normalized[k] for k in patch):
        raise ValueError("请核对新值，当前记录已是这个值。")
    return {
        "kind": cmd.kind,
        "month": cmd.month,
        "target": cmd.target,
        "edit": True,
        "base_version": version,
        "revision": row["revision"],
        **{k: normalized[k] for k in patch},
    }


def review(
    conn: Connection, user: str, tid: UUID, action_id: UUID, record: Record
) -> dict[str, Any]:
    # Caller has locked the user's completed turn. Only successful form actions qualify.
    args = conn.scalar(
        text("""SELECT a.payload->'args' FROM turn_event a JOIN turn_event r
        ON r.turn_id=a.turn_id AND r.payload->>'id'=a.payload->>'id'
        WHERE a.turn_id=:tid AND a.kind='page.action' AND a.payload->>'id'=:aid
        AND r.kind='tool.result' AND r.payload->'result'->>'outcome'='ok'"""),
        {"tid": tid, "aid": str(action_id)},
    )
    if not args or not args.get("edit"):
        raise HTTPException(409, "没有可核对的预填表单")
    kind = record.kind
    data = record.model_dump(mode="json")
    if args["kind"] != kind or args["target"] != data[PAGES[kind]["key"]]:
        raise HTTPException(409, "表单目标与原指令不一致")
    prior = card(conn, tid)
    if prior:
        if prior["changes"][0]["after"] != {k: data[k] for k in FIELDS[kind]}:
            raise HTTPException(409, "已生成不同内容的草稿，请重新打开原会话核对")
        return prior
    params = scope(conn, user, args["month"])
    lock_space(conn, params)
    if current(conn, params) != args["base_version"]:
        raise HTTPException(409, "当月数据已变化，请关闭表单、刷新并重新预填")
    result = preview(conn, tid, params, [(kind, data)])
    if "error" in result:
        raise HTTPException(409, result["error"])
    draft = card(conn, tid)
    if not draft or draft["changes"][0]["revision"] != args["revision"]:
        raise HTTPException(409, "记录已变更，请刷新后重新预填")
    if field := args.get("draft_field"):
        change = draft["changes"][0]
        if any(change["before"][k] != v for k, v in change["after"].items() if k != field):
            raise HTTPException(409, "此助手窗口不允许修改该字段，请从基础数据页面手动编辑。")
    return draft
