"""Offline teaching adapter: deterministic extraction, the same real SQL tools."""

import re
from typing import Any
from uuid import UUID

from app.pages import describe
from app.tools.executor import execute
from app.tools.registry import REGISTRY

MONTH = re.compile(r"(?<!\d)(\d{4})\s*[年./-]\s*(\d{1,2})(?!\d)\s*月?")
WORDS = {
    "demand": r"需求|订单",
    "capacity": r"产能|生产能力|产线|生产线|日产量",
    "calendar": r"日历|工作日|开工|休息|放假|上班|几天|[0-9]日(?!产)|[0-9]号",
    "priority": r"优先|先生产",
}
WRITE = r"修改|调整|改为|改成|改到|调到|设置|删除|新增|添加|更新|改一下|设为|调为|写入"


def extract(question: str, previous: str = "") -> list[tuple[str, dict[str, Any]]]:
    original = question
    matches = MONTH.findall(question)
    if len(matches) > 1:
        raise ValueError("离线模式请每次查询一个月份。")
    month_match = matches or MONTH.findall(previous)
    kinds = {k for k, pattern in WORDS.items() if re.search(pattern, question)}
    if re.search("全部基础数据|四类|四张表|所有基础数据", question):
        kinds = set(WORDS)
    if not kinds and re.search(r"查询|查一下|呢|\d{4}|[A-Za-z]\d", question):
        kinds = {k for k, pattern in WORDS.items() if re.search(pattern, previous)}
        if kinds and matches:
            question = previous + " " + question
    if not kinds and re.search(r"\d{4}-\d{1,2}-\d{1,2}", question):
        kinds.add("calendar")
    if not kinds:
        return []
    if not month_match or (not matches and re.search(r"下月|上月|本月|个月|\d+月", original)):
        raise ValueError("请补充完整月份，例如 2027 年 1 月。")
    y, m = month_match[-1]
    if not 1 <= int(m) <= 12:
        raise ValueError("月份应为 1 到 12。")
    month = f"{y}-{int(m):02d}"
    body = MONTH.sub(" ", question.upper())
    product = re.search(r"产品\s*([A-Z0-9][A-Z0-9_-]*)|([A-Z][A-Z0-9_-]*)\s*产品", body)
    if not product and not re.search(r"(?:产线|生产线)\s*[A-Z]", body):
        product = re.search(r"(?<![A-Z0-9])([A-Z])(?![A-Z0-9])", body)
    line = re.search(
        r"(?<![A-Z0-9])(L\d+)(?![A-Z0-9])|(?:产线|生产线)\s*([A-Z0-9][A-Z0-9_-]*)", body
    )
    day = re.search(r"(?<![A-Z0-9])(\d{1,2})\s*(?:日(?!产)|号)", body)
    iso_day = re.search(r"\d{4}-\d{1,2}-(\d{1,2})", question)
    if iso_day:
        day = iso_day
    if re.search("月产能|月度产能|总产能|产能上限", body):
        kinds.update(["capacity", "calendar"])
    calls = []
    for name, spec in REGISTRY.items():
        if spec.kind not in kinds:
            continue
        args: dict[str, Any] = {"month": month}
        if spec.kind != "calendar" and product:
            args["product"] = next(v for v in product.groups() if v)
        if spec.kind == "capacity" and line:
            args["line"] = line[1] or line[2]
        if spec.kind == "calendar" and day:
            args["day"] = int(day[1])
        calls.append((name, args))
    return calls


def render(kind: str, r: dict[str, Any]) -> str:
    if not r["matched"]:
        return "未查到匹配的记录，不能当作零。"
    if kind == "calendar":

        def days(key: str) -> str:
            return "、".join(map(str, r[key])) or "无"

        return f"开工 {len(r['working'])} 天（{days('working')}），休息日（{days('rest')}），未配置（{days('missing')}）。"
    items = r["items"]
    if kind == "demand":
        lines = [f"{i['product']}：{i['quantity']} 件" for i in items]
        lines.append(f"合计 {r['total_units']} 件")
    elif kind == "capacity":
        lines = [
            f"{i['line']}：{i['daily_capacity']} 件/天，支持 {'、'.join(i['products'])}"
            for i in items
        ]
        lines.append(f"合计日产能 {r['daily_units']} 件")
    else:
        lines = [f"{i['product']}：{i['priority']}" for i in items]
    if r["truncated"]:
        lines.append(f"共 {r['matched']} 条，明细仅展示部分，合计按全部匹配记录计算。")
    return "\n".join(lines)


def propose(question: str) -> list[tuple[str, dict[str, Any]]]:
    months = {f"{y}-{int(m):02}" for y, m in MONTH.findall(question)}
    if len(months) != 1:
        raise ValueError
    month = months.pop()
    calls: list[tuple[str, dict[str, Any]]] = []
    for clause in re.split("[，,；;、]", MONTH.sub("", question)):
        body = re.sub(r"\s+", "", clause.upper()).strip("。！")
        parts = re.split("修改为|调整为|调整到|改为|改成|改到|调到|设为|调为|设置为", body)
        if len(parts) != 2 or re.search("不要|不改|取消|删除|新增|添加", body):
            raise ValueError
        left, right = parts
        args: dict[str, Any] = {"month": month}
        if day := re.fullmatch(r"(?:请)?[把将]?(?:日历)?-?(\d{1,2})[日号]?", left):
            if right not in ("开工", "休息", "休息日", "工作日"):
                raise ValueError
            kind = "calendar"
            args.update(
                work_date=f"{month}-{int(day[1]):02}", is_working=right in ("开工", "工作日")
            )
        else:
            match = re.fullmatch(
                r"(?:请)?[把将]?(?:产品|产线|生产线)?([A-Z0-9_-]+)的?(生产需求|需求量?|日产能|产能|优先级)(?:从(\d+)件?)?",
                left,
            )
            if not match:
                raise ValueError
            args["code"] = match[1]
            if match[2] == "优先级":
                if right not in ("高", "中", "低") or match[3]:
                    raise ValueError
                kind = "priority"
                args["priority"] = {"高": "high", "中": "medium", "低": "low"}[right]
            else:
                kind = "capacity" if "产能" in match[2] else "demand"
                args["quantity" if kind == "demand" else "daily_capacity"] = int(
                    right.removesuffix("件")
                )
                if match[3]:
                    args["expected"] = int(match[3])
        calls.append(("preview_" + kind + "_change", args))
    return calls


def answer(tid: UUID, messages: list[dict[str, str]], context: dict[str, Any] | None = None) -> str:
    question = messages[-1]["content"]
    previous = messages[-3]["content"] if len(messages) >= 3 else ""
    if question.strip() in ("确认", "取消", "确认修改", "取消修改"):
        return "请在草稿卡片上点击确认或取消。聊天文字不会提交修改。"
    if re.search(WRITE, question):
        return "请明确一个月份、已有编号或日期和目标值，例如「把2027年1月产品A的需求改为350件」。"
    if (
        context
        and not MONTH.search(question)
        and re.search(
            "这条产线|这条生产线|这个产品|这一天|当天|当前产线|当前产品|当前记录|这条数据", question
        )
    ):
        return describe(context)
    if (
        context
        and not MONTH.search(question)
        and not re.search(r"下月|上月|本月|个月|\d+月|\d{4}年", question)
    ):
        question = context["month"] + " " + question
        previous = ""
    if previous and re.search("刚才问|上一个问题", question):
        return f"上一轮你问的是「{previous[:200]}」。"
    try:
        calls = extract(question, previous)
    except ValueError as exc:
        return str(exc)
    if not calls:
        return "离线模式支持查询当前工作空间的生产数据。试试「查询 2027 年 1 月的四类基础数据」。"
    results = execute(tid, calls)
    labels = {
        "demand": "生产需求",
        "capacity": "生产能力",
        "calendar": "工作日历",
        "priority": "产品优先级",
    }
    blocks = []
    by_kind = {}
    for (name, args), r in zip(calls, results, strict=True):
        kind = REGISTRY[name].kind
        by_kind[kind] = r
        filters = " ".join(str(v) for v in args.values())
        if "error" in r:
            return str(r["error"])
        if "page_version" in r:
            filters += f" · 页面版本 v{r['page_version']}"
        blocks.append(f"{filters} · {labels[kind]}\n" + render(kind, r))
    cap = by_kind.get("capacity", {})
    cal = by_kind.get("calendar", {})
    if cap.get("matched") and cal and not cal["missing"] and "day" not in cal["filters"]:
        blocks.append(f"月产能上限 {cap['daily_units'] * len(cal['working'])} 件。")
    return "\n\n".join(blocks)
