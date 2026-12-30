"""The identity is recovered from the persisted turn, never from model arguments."""

import calendar
import json
import logging
import time
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import engine, verify_target
from app.events import emit
from app.inputs.drafts import preview
from app.inputs.schemas import Kind
from app.inputs.service import read_rows, scope
from app.inputs.versions import current, lock_space
from app.rbac import turn_permissions
from app.tools.registry import PREVIEWS, REGISTRY

LEVELS = {"high": "高", "medium": "中", "low": "低"}


def summarize(kind: str, args: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    product = args.get("product")
    line = args.get("line")
    if product:
        rows = (
            [r for r in rows if product in r["products"]]
            if kind == "capacity"
            else [r for r in rows if r["code"] == product]
        )
    if line:
        rows = [r for r in rows if r["code"] == line]
    result: dict[str, Any] = {"filters": args, "matched": len(rows)}
    if kind == "calendar":
        year, month = map(int, args["month"].split("-"))
        count = calendar.monthrange(year, month)[1]
        day = args.get("day")
        if day and day > count:
            raise ValueError("日期无效")
        flags = {r["work_date"].day: r["is_working"] for r in rows}
        days = [day] if day else list(range(1, count + 1))
        result.update(
            working=[n for n in days if flags.get(n) is True],
            rest=[n for n in days if flags.get(n) is False],
            missing=[n for n in days if n not in flags],
            matched=sum(n in flags for n in days),
        )
        return result
    if not rows:
        return result
    if kind == "demand":
        result["total_units"] = sum(r["quantity"] for r in rows)
        items = [{"product": r["code"], "quantity": r["quantity"]} for r in rows]
    elif kind == "capacity":
        result["daily_units"] = sum(r["daily_capacity"] for r in rows)
        items = [
            {"line": r["code"], "daily_capacity": r["daily_capacity"], "products": r["products"]}
            for r in rows
        ]
    else:
        items = [{"product": r["code"], "priority": LEVELS[r["priority"]]} for r in rows]
    # Totals include all matching rows, even when the detail has to be clipped.
    detail = []
    budget = 4000
    for item in items[:50]:
        budget -= len(json.dumps(item, ensure_ascii=False))
        if budget < 0:
            break
        detail.append(item)
    result.update(items=detail, truncated=len(detail) < len(items))
    return result


Parsed = tuple[str, Kind, dict[str, Any]]


def trace(tid: UUID, kind: str, events: list[dict[str, Any]]) -> None:
    # Never append a tool event after cancellation or turn.done.
    with engine.begin() as conn:
        verify_target(conn)
        if not conn.scalar(
            text("SELECT id FROM chat_turn WHERE id=:id AND status='streaming' FOR UPDATE"),
            {"id": tid},
        ):
            raise ValueError("任务已停止")
        for event in events:
            emit(conn, tid, kind, event)


def execute(
    tid: UUID, calls: list[tuple[str, dict[str, Any]]], *, comparison: bool = False
) -> list[dict[str, Any]]:
    try:
        parsed = parse_calls(calls)
    except ValueError:
        # Do not persist arbitrary provider names, malformed arguments or exception text.
        name = (
            next((n for n, _ in calls if n in REGISTRY or n in PREVIEWS), None)
            if len(calls) == 1
            else None
        )
        trace(
            tid,
            "tool.result",
            [
                {
                    "id": str(uuid4()),
                    "name": name,
                    "result": {"error": "工具名、次数或参数校验未通过，整批未执行。"},
                }
            ],
        )
        raise
    ids = [str(uuid4()) for _ in parsed]
    trace(
        tid,
        "tool.start",
        [
            {"id": i, "name": name, "args": args}
            for i, (name, _, args) in zip(ids, parsed, strict=True)
        ],
    )
    start = time.monotonic()
    try:
        results = run_batch(tid, parsed)
    except (ValueError, SQLAlchemyError) as exc:
        message = (
            "参数或日期无效，整批未完成。"
            if isinstance(exc, ValueError)
            else "数据库执行异常，请稍后重试。"
        )
        trace(tid, "tool.result", [{"id": i, "result": {"error": message}} for i in ids])
        raise ValueError(message) from exc
    elapsed = round((time.monotonic() - start) * 1000)
    trace(
        tid,
        "tool.result",
        [
            {
                "id": i,
                "result": result,
                "batch_ms": elapsed,
                **({"comparison_base": True} if comparison and i == ids[-1] else {}),
                **({"timing_ms": result.pop("timing_ms")} if "timing_ms" in result else {}),
            }
            for i, result in zip(ids, results, strict=True)
        ],
    )
    return results


def parse_calls(calls: list[tuple[str, dict[str, Any]]]) -> list[Parsed]:
    if not 1 <= len(calls) <= 8:
        raise ValueError("工具次数超限")
    parsed = []
    for name, raw in calls:
        tool = REGISTRY.get(name) or PREVIEWS.get(name)
        if not tool:
            raise ValueError("未注册的工具")
        args = tool.schema.model_validate(raw).model_dump(exclude_none=True)
        for key in ("product", "line", "code"):
            if key in args:
                args[key] = args[key].upper()
        if "products" in args:
            args["products"] = [item.upper() for item in args["products"]]
        parsed.append((name, tool.kind, args))
    return parsed


def run_batch(tid: UUID, parsed: list[Parsed]) -> list[dict[str, Any]]:
    results = []
    previews = [(kind, args) for name, kind, args in parsed if name in PREVIEWS]
    if previews and (
        len(previews) != len(parsed) or len({args["month"] for _, args in previews}) != 1
    ):
        return [{"error": "请单独提交同一个月的修改请求，不要混合查询。"} for _ in parsed]
    with engine.begin() as conn:
        if not previews:
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        verify_target(conn)
        uid = conn.scalar(
            text("""SELECT c.owner_id FROM chat_turn t
         JOIN conversation c ON c.id=t.conversation_id
         WHERE t.id=:tid AND t.status='streaming'"""),
            {"tid": tid},
        )
        if not uid:
            raise ValueError("任务已停止")
        if ("inputs.write" if previews else "inputs.read") not in turn_permissions(
            conn, tid, lock=bool(previews)
        ):
            return [{"error": "当前角色无权调用此工具。"} for _ in parsed]
        ctx = conn.scalar(text("SELECT page_context FROM chat_turn WHERE id=:id"), {"id": tid})
        if previews:
            if ctx and (ctx["historical"] or ctx["form"] != "closed"):
                return [{"error": "历史版本或表单打开期间不能生成修改草稿。"} for _ in parsed]
            params = scope(conn, str(uid), previews[0][1]["month"])
            lock_space(conn, params)
            if (
                ctx
                and ctx["month"] == previews[0][1]["month"]
                and current(conn, params) != ctx["version"]
            ):
                return [{"error": "页面版本已变更，请刷新后重新预览。"} for _ in parsed]
            result = preview(conn, tid, params, previews)
            return [result for _ in parsed]
        for name, kind, args in parsed:
            began = time.time_ns() // 1000000
            params = scope(conn, str(uid), args["month"])
            same_page_month = ctx and ctx["month"] == args["month"]
            if same_page_month and ctx["version"] != current(conn, params):
                saved = conn.scalar(
                    text("""SELECT snapshot FROM input_version
                  WHERE workspace_id=:workspace_id AND month=:month AND version=:v"""),
                    {**params, "v": ctx["version"]},
                )
                if not saved:
                    raise ValueError("找不到页面版本")
                rows = saved[kind]
                if kind == "calendar":
                    for row in rows:
                        row["work_date"] = date.fromisoformat(row["work_date"])
            else:
                rows = read_rows(conn, params, kind)
            result = summarize(kind, args, rows)
            if same_page_month:
                result["page_version"] = ctx["version"]
            result["timing_ms"] = [began, time.time_ns() // 1000000]
            results.append(result)
            logging.getLogger(__name__).info(
                "turn=%s tool=%s matched=%s", tid, name, result["matched"]
            )
    return results


def preview_message(result: dict[str, Any]) -> str:
    if result.get("error"):
        return str(result["error"])
    return f"已生成 {result['count']} 项修改草稿，尚未生效。请核对下方差异，只有点击确认才会保存。"
