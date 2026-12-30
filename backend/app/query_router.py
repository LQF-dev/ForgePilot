"""Read-only continuations. Only explicit, compatible filters survive a topic change."""

import re
from datetime import date
from typing import Any
from uuid import UUID

from app.pages import PAGES
from app.query_context import ProductChoice, Query, previous_query
from app.tools import demo
from app.tools.executor import execute, trace

MONTH = r"(?:(?:[1-9]\d{3}年)?\d{1,2}月份?|[1-9]\d{3}[-./]\d{1,2}|[上下]个?月)"
CODE = r"[A-Z0-9][A-Z0-9_-]{0,31}"
METRICS = {
    "需求": "demand",
    "需求量": "demand",
    "生产需求": "demand",
    "优先级": "priority",
    "日产能": "capacity",
    "产能": "capacity",
    "生产能力": "capacity",
    "工作日历": "calendar",
    "日历": "calendar",
    "开工情况": "calendar",
}
FOLLOW = re.compile(
    rf"(?:那么|那|再)?(?:换成|查一下|查询|看看)?(?P<month>{MONTH})?的?"
    rf"(?:(?P<it>它|该产品|该产线)|产品(?P<product>{CODE})|(?:生产线|产线)(?P<line>{CODE})"
    rf"|(?P<short>L\d+)|(?P<day>\d{{1,2}})[日号])?的?"
    rf"(?P<metric>{'|'.join(METRICS)})?(?:呢|是多少|有多少|多少|怎么样)?[?]?"
)
COMPARE = re.compile(
    rf"(?:那|再)?(?:跟|和|与|对比|相比|比)(?P<base>{MONTH})(?:相?比|对比)?[,]?"
    r"(?:呢|怎么样|如何|差多少|有什么变化|变化多少|(?:增加|增长|减少|多|少|高|低|下降)了?多少)?[?]?"
)
CLARIFY = "请明确查询月份、指标和对象，例如「查询2027年1月产品A的需求量」。"


def needs_fresh_data(question: str) -> bool:
    """Guard concrete input lookups, not general explanations or hypothetical edits."""
    if re.search(
        r"怎么|如何操作|为什么|什么是|是什么意思|定义|假设|如果|假如|无需查|不要查|不用查|回顾|复述",
        question,
    ):
        return False
    metric = re.search(r"需求|产能|工作日历|开工|工作日|优先级|支持产品|要排多少", question)
    scope = re.search(r"产品|产线|生产线|[Ll]\d+|月|刚才|前面|上次|这款|该款|它", question)
    lookup = re.search(
        r"查|看|多少|几件|几天|哪个|哪款|哪些|谁|是否开工|对比|比较|相差|差值|变化|增长|降幅|上升|下降|多一点|高一点|算下|统计",
        question,
    )
    return bool(
        lookup
        and (
            metric or (scope and re.search(r"差值|相差|多几件|变化率|增长率|几件|百分比", question))
        )
    )


def month_of(original: str, token: str) -> str:
    year, month = map(int, original.split("-"))
    if token.startswith(("上", "下")):
        year, offset = divmod(year * 12 + month - 1 + (1 if token.startswith("下") else -1), 12)
        month = offset + 1
    else:
        digits = re.findall(r"\d+", token)
        month = int(digits[-1])
        if len(digits) == 2:
            year = int(digits[0])
    if not (1000 <= year <= 9999 and 1 <= month <= 12):
        raise ValueError("请核对年月。")
    return f"{year:04}-{month:02}"


def render(query: Query, result: dict[str, Any]) -> str:
    if "error" in result:
        return str(result["error"])
    label = f"{query.args['month']} · {PAGES[query.kind]['title']}"
    if "page_version" in result:
        label += f" · 页面版本 v{result['page_version']}"
    return label + "\n" + demo.render(query.kind, result)


def compare(tid: UUID, query: Query, token: str) -> str:
    month = month_of(query.args["month"], token)
    base = Query(query.kind, {**query.args, "month": month})
    if month == query.args["month"]:
        return "两个查询月份相同，请指定另一个月份。"
    if "day" in query.args:
        date.fromisoformat(f"{month}-{query.args['day']:02}")
    now, before = execute(tid, [query.call(), base.call()], comparison=True)
    if "error" in now or "error" in before:
        return str(now.get("error") or before.get("error"))
    detail = render(base, before) + "\n" + render(query, now)
    if not now["matched"] or not before["matched"]:
        return detail + "\n缺少匹配数据，无法比较。"
    if query.kind == "priority":
        return detail
    if query.kind == "calendar":
        if now["missing"] or before["missing"]:
            return detail + "\n日历未配置完整，无法比较。"
        a, b, unit = len(now["working"]), len(before["working"]), "天"
    else:
        key, unit = ("daily_units", "件/天") if query.kind == "capacity" else ("total_units", "件")
        a, b = now[key], before[key]
    change = "持平" if a == b else f"{'增加' if a > b else '减少'} {abs(a - b)} {unit}"
    rate = f"变化率 {(a - b) / b:.2%}" if b else "基期为零，不计算变化率"
    return detail + f"\n{query.args['month']} 相比 {month} {change}，{rate}。"


CHOICE_REPLY = re.compile(rf"(?:选择|就选|选|就要|要)?(?:产品)?({CODE})(?:吧|呢)?[?]?")


def resolve_product(
    tid: UUID, choice: ProductChoice, match: re.Match[str] | None, reply: re.Match[str] | None
) -> str:
    kind = choice.kind
    month = choice.month
    product = reply[1] if reply else None
    if match:
        if match["line"] or match["short"] or match["day"] or match["it"] == "该产线":
            return CLARIFY
        if match["metric"]:
            metric = METRICS[match["metric"]]
            if metric not in ("demand", "priority"):
                return CLARIFY
            kind = "priority" if metric == "priority" else "demand"
        if match["month"]:
            month = month_of(month, match["month"])
        if match["product"]:
            product = match["product"]
    if product in choice.products:
        query = Query(kind, {"month": month, "product": product})
        return render(query, execute(tid, [query.call()])[0])

    # The existing status event keeps SSE sequence numbers contiguous on old clients.
    pending = ProductChoice(kind=kind, month=month, products=choice.products, pending=True)
    trace(tid, "status", [{"query_choice": pending.model_dump()}])
    names = ["产品 " + code for code in choice.products]
    options = "、".join(names[:-1]) + " 还是" + names[-1]
    label = "优先级" if kind == "priority" else "需求量"
    return f"你想查询{options} 的{label}？"


def followup(tid: UUID, q: str, grants: set[str]) -> str | None:
    comp = COMPARE.fullmatch(q)
    m = FOLLOW.fullmatch(q)
    reply = None if m and m["month"] else CHOICE_REPLY.fullmatch(q)
    if (
        not reply
        and not comp
        and (
            not m
            or not any(m.groups())
            or not (m["it"] or q.startswith(("那", "换成", "再查")) or "呢" in q or m["month"])
        )
    ):
        return None
    if "inputs.read" not in grants:
        return None if reply else "当前角色无权查询基础数据。"
    prev = previous_query(tid)
    if reply and not (isinstance(prev, ProductChoice) and prev.pending):
        if not m or not ("呢" in q or q.startswith("那")):
            return None
        reply = None
    if isinstance(prev, ProductChoice):
        return CLARIFY if comp else resolve_product(tid, prev, m, reply)
    if not prev:
        return CLARIFY
    if comp:
        return compare(tid, prev, comp["base"])
    assert m
    args = dict(prev.args)
    kind = METRICS.get(m["metric"], prev.kind)
    if kind != prev.kind and {kind, prev.kind} != {"demand", "priority"}:
        return CLARIFY
    if m["month"]:
        args["month"] = month_of(args["month"], m["month"])
    if m["product"]:
        if kind not in ("demand", "priority", "capacity"):
            return CLARIFY
        args["product"] = m["product"]
    if line := m["line"] or m["short"]:
        if kind != "capacity":
            return CLARIFY
        args["line"] = line
    if m["day"]:
        if kind != "calendar":
            return CLARIFY
        args["day"] = int(m["day"])
    if "day" in args:
        date.fromisoformat(f"{args['month']}-{args['day']:02}")
    if m["it"]:
        if m["it"] == "该产品" and "product" not in args:
            return CLARIFY
        if m["it"] == "该产线" and "line" not in args:
            return CLARIFY
        if len(args) != 2:
            return "请明确要查询的产品、产线或日期。"
    query = Query(kind, args)
    return render(query, execute(tid, [query.call()])[0])
