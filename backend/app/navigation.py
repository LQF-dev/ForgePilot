"""Constrained navigation only. Never send URLs, scripts or form values."""

import re
from datetime import date
from typing import Any, Literal, Never
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import forms
from app.db import engine, verify_target
from app.events import emit
from app.inputs.schemas import Kind
from app.pages import PAGES


class Navigation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    kind: Kind = Field(
        description="生产需求 demand，生产能力 capacity，工作日历 calendar，产品优先级 priority"
    )
    month: str = Field(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$", description="YYYY-MM")
    keyword: str = Field(
        default="",
        max_length=32,
        description="只用于筛选。产品或产线编号、日期、开工、休息、高、中、低。未要求筛选时省略。",
    )
    target: str = Field(
        default="",
        max_length=32,
        description="只用于精确定位。唯一产品或产线编号、YYYY-MM-DD 日期。未要求定位时省略。",
    )


def intent(q: str) -> bool:
    return forms.intent(q) or bool(
        re.search(
            "打开|跳转|切换|切到|转到|进入|定位|高亮|选中|找到|筛选|过滤|只看|只显示|带我去|选择月份|选择到|选到|选择20|切换月份|换到|切至|切回|显示全部",
            q,
        )
        and not re.search(
            "(?<!帮)我选中|选中的是|选中了哪|当前选中|选中记录|选中的|打开了吗|打开了什么|正在|已经|是否|未保存|怎么|如何|不要打开|不要切换|别打开|有没有|为什么",
            q,
        )
    )


def parse_month(q: str, ctx: dict[str, Any] | None) -> str:
    fallback = ctx["month"] if ctx else "2027-01"
    dates = re.findall(r"(\d{4})\s*[年./-]\s*(\d{1,2})(?!\d)", q)
    if len(dates) > 1 or re.search("下个?月|上个?月|今年|去年|明年|本月", q):
        raise ValueError("请一次指定一个明确月份，例如 2027 年 1 月。")
    if len(re.findall(r"(?<!\d)\d{1,2}月", q)) > 1 or (not dates and re.search(r"\d{4}年", q)):
        raise ValueError("请一次指定一个完整的年月。")
    if dates:
        return f"{dates[0][0]}-{int(dates[0][1]):02}"
    m = re.search(r"(?<!\d)(\d{1,2})\s*月", q)
    if m and not ctx:
        raise ValueError("请补充年份，例如 2027 年 1 月。")
    return f"{fallback[:4]}-{int(m[1]):02}" if m else str(fallback)


def check(cmd: Navigation, q: str, month: str) -> Navigation:
    if cmd.month != month:
        raise ValueError("请核对月份。")
    for field in ("keyword", "target"):
        v = getattr(cmd, field).upper()
        if not v:
            continue
        if cmd.kind == "calendar" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            parsed_date = date.fromisoformat(v)
            if not v.startswith(month + "-") or not re.search(
                rf"(?:(?<!\d)0?{parsed_date.day}\s*[日号]|\d{{4}}[-./]\d{{1,2}}[-./]0?{parsed_date.day}(?!\d))",
                q,
            ):
                raise ValueError("定位日期必须在指定月份内。")
        elif field == "keyword" and v in (
            {"calendar": ["开工", "休息"], "priority": ["高", "中", "低"]}.get(cmd.kind, [])
        ):
            if v not in q:
                raise ValueError("请明确筛选条件。")
        elif (
            cmd.kind == "calendar"
            or not re.fullmatch("[A-Z0-9][A-Z0-9_-]{0,31}", v)
            or not re.search(r"(?<![A-Z0-9_-])" + re.escape(v) + r"(?![A-Z0-9_-])", q.upper())
        ):
            raise ValueError("请给出明确的筛选条件、编号或完整日期。")
        setattr(cmd, field, v)
    if re.search("定位|高亮|选中|找到", q) and not cmd.target:
        raise ValueError("请指定一条要定位的记录。")
    if (
        re.search("筛选|过滤|只看|只显示", q)
        and not re.search("清除|取消|清空|全部", q)
        and not cmd.keyword
    ):
        raise ValueError("请明确一个筛选条件。")
    return cmd


def offline(q: str, ctx: dict[str, Any] | None, month: str) -> dict[str, str]:
    body = re.sub(r"\s+", "", q.upper())
    kinds = [
        k
        for k, pattern in {
            "demand": "需求|订单",
            "capacity": "产能|生产能力|产线|生产线",
            "calendar": "日历|开工|休息|工作日",
            "priority": "优先",
        }.items()
        if re.search(pattern, body)
    ]
    if len(kinds) > 1:
        raise ValueError("请一次选择一个业务页签。")
    day = re.search(
        r"(?:月|\d{4}[-./]\d{1,2}[-./])?(?<!\d)(\d{1,2})(?:日(?!产)|号)", body
    ) or re.search(r"\d{4}[-./]\d{1,2}[-./](\d{1,2})", body)
    if len(re.findall(r"(?<!\d)\d{1,2}(?:日(?!产)|号)", body)) > 1:
        raise ValueError("请一次定位一个日期。")
    codes = re.findall(r"[A-Z][A-Z0-9_-]*", body)
    if not codes and (numeric := re.search(r"(?:产品|产线|编号)([0-9][0-9_-]*)", body)):
        codes = [numeric[1]]
    if (
        len(codes) == 2
        and re.search("筛选|过滤|只看|只显示", body)
        and re.search("定位|高亮|找到|选中", body)
    ):
        if (loc := re.search("定位|高亮|找到|选中", body)) and loc.start() < body.index(codes[0]):
            codes.reverse()
        if not kinds and not ctx:
            raise ValueError("请指定筛选的页面。")
        return {
            "kind": kinds[0] if kinds else str((ctx or {})["kind"]),
            "month": month,
            "keyword": codes[0],
            "target": codes[1],
        }
    if len(codes) > 1:
        raise ValueError("请一次指定一个编号。")
    code = codes[0] if codes else ""
    kind = (
        kinds[0]
        if kinds
        else "calendar"
        if day
        else "capacity"
        if re.fullmatch("L[0-9]+", code)
        else ""
    )
    if (
        not kind
        and ctx
        and not re.search("打开|进入|跳转|页面|页签|管理|报表|报告|设置", body)
        and (code or re.search("月|筛选|只看|只显示|过滤|全部|20[0-9]{2}-", body))
    ):
        kind = ctx["kind"]
    if (
        kind in ("capacity", "calendar")
        and "产品" in body
        and not kinds
        and not re.search("筛选|过滤|支持|只看", body)
    ):
        raise ValueError("请说明要定位生产需求还是产品优先级。")
    if not kind and "基础数据" in body:
        kind = "demand"
    if not kind:
        raise ValueError("请指定生产需求、生产能力、工作日历或产品优先级。")
    target = f"{month}-{int(day[1]):02}" if day else code
    keyword = ""
    if not re.search("清除|取消|清空|全部", body):
        if kind == "calendar" and not day:
            keyword = "休息" if "休息" in body else "开工" if "开工" in body else ""
        if kind == "priority":
            match = re.search("高(?!亮)|(?<!选)中(?!的)|低", body)
            if match:
                keyword = match[0]
        if re.search("筛选|过滤|只看|只显示|支持产品", body) and not keyword:
            keyword = target
            if not re.search("定位|高亮|找到|选中", body):
                target = ""
    return {"kind": kind, "month": month, "keyword": keyword, "target": target}


class AwaitPage(Exception):
    """The worker can take another job. The browser receipt completes this turn."""


DESTINATIONS = {
    "planning": ("排程管理", "tasks.read"),
    "reports": ("报告中心", "reports.read"),
}


class Destination(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    destination: Literal["planning", "reports"]


def dispatch(
    tid: UUID,
    cmd: Navigation | forms.Edit | Destination,
    usage: dict[str, int],
    q: str = "",
    *,
    draft_field: str | None = None,
) -> Never:
    args = cmd.model_dump(exclude_defaults=True)
    if (
        isinstance(cmd, Navigation)
        and cmd.kind == "capacity"
        and cmd.keyword
        and re.search("支持|可生产|能生产", q)
    ):
        args["products_only"] = True
    action: dict[str, Any] = {"id": str(uuid4()), "args": args}
    with engine.begin() as conn:
        from app.rbac import turn_permissions

        verify_target(conn)
        permission = (
            DESTINATIONS[cmd.destination][1] if isinstance(cmd, Destination) else "inputs.read"
        )
        if permission not in turn_permissions(conn, tid, lock=True):
            raise ValueError("当前账号无权操作页面")
        if not conn.scalar(
            text("SELECT id FROM chat_turn WHERE id=:t AND status='streaming' FOR UPDATE"),
            {"t": tid},
        ):
            raise ValueError("已停止")
        conn.execute(
            text("UPDATE chat_turn SET tokens=:n WHERE id=:t"), {"n": usage.get("total"), "t": tid}
        )
        name = "navigate_page"
        if isinstance(cmd, forms.Edit):
            name = "prefill_form"
            action["args"] = forms.prepare(conn, tid, cmd)
            if draft_field:
                action["args"]["draft_field"] = draft_field
        emit(conn, tid, "tool.start", {**action, "name": name})
        emit(conn, tid, "page.action", action)
    raise AwaitPage


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    outcome: Literal["ok", "missing", "ambiguous", "busy", "failed", "changed"]
    count: int = Field(ge=0, le=2147483647)


ERRORS = {
    "missing": "在当前筛选结果中没有找到指定记录。",
    "ambiguous": "存在多条匹配记录，请明确编号。",
    "busy": "表单已打开，请先保存或取消编辑。",
    "failed": "页面数据加载失败，请刷新后重试。",
    "changed": "页面已切换，本次操作已停止。",
    "timeout": "未收到页面回执，请查看页面后重新发起操作。",
}


def complete(conn: Connection, tid: UUID, action: dict[str, Any], outcome: str, count: int) -> None:
    args = action["args"]
    destination = args.get("destination")
    label = (
        DESTINATIONS[destination][0]
        if destination
        else f"{args['month']} · {PAGES[args['kind']]['title']}"
    )
    if args.get("keyword"):
        label += " · 筛选「" + args["keyword"] + "」"
    result: dict[str, Any] = {"outcome": outcome}
    if outcome == "ok":
        answer = f"已打开{label}。" if destination else f"已打开 {label}，共 {count} 条记录。"
        if args.get("target"):
            answer += f"已定位并高亮 {args['target']}。"
        if args.get("edit"):
            filled = any(k in args for k in PAGES[args["kind"]]["editable"])
            answer = (
                f"已打开 {label} · {args['target']} 的编辑窗口。"
                + ("已预填，" if filled else "")
                + "尚未保存。请在表单中核对修改并确认。"
            )
        result.update(matched=count, summary=answer)
    else:
        answer = label + "。" + ERRORS[outcome]
        result["error"] = answer
    emit(conn, tid, "tool.result", {"id": action["id"], "result": result})
    if action.get("planned"):
        from app import supervisor

        supervisor.receipt(conn, tid, action, answer, outcome)
    else:
        finish(conn, tid, answer)


def finish(conn: Connection, tid: UUID, answer: str) -> None:
    row = conn.execute(
        text("""UPDATE chat_turn SET answer=:a,status='completed',
        first_ms=cast(extract(epoch from (now()-created_at))*1000 as int)
        WHERE id=:t AND status='streaming' RETURNING first_ms,tokens"""),
        {"a": answer, "t": tid},
    ).first()
    if not row:
        return
    emit(conn, tid, "delta", {"text": answer})
    emit(
        conn,
        tid,
        "turn.done",
        {"status": "completed", "first_ms": row.first_ms, "tokens": row.tokens},
    )


WAITING = """SELECT t.id,e.payload,t.updated_at < now()-interval '30 seconds' AS expired
 FROM chat_turn t JOIN turn_event e ON e.turn_id=t.id AND e.seq=t.seq
 WHERE t.status='streaming' AND e.kind='page.action'"""


def receive(conn: Connection, tid: UUID, key: UUID, action_id: UUID, receipt: Receipt) -> None:
    row = conn.execute(
        text(WAITING + " AND t.id=:t AND t.request_key=:k FOR UPDATE OF t"), {"t": tid, "k": key}
    ).first()
    if not row or row.payload["id"] != str(action_id):
        raise HTTPException(409, "操作已结束或请求不匹配")
    if receipt.outcome == "ok" and row.payload["args"].get("target") and not receipt.count:
        raise HTTPException(422, "没有匹配记录")
    complete(conn, tid, row.payload, "timeout" if row.expired else receipt.outcome, receipt.count)


def expire_actions(conn: Connection) -> None:
    for row in conn.execute(
        text(
            WAITING + " AND t.updated_at < now()-interval '30 seconds' FOR UPDATE OF t SKIP LOCKED"
        )
    ):
        complete(conn, row.id, row.payload, "timeout", 0)
