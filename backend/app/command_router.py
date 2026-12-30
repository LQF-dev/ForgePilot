"""Local chat commands. A turn can emit one page action OR create one pending draft."""

import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from app import forms
from app import navigation as nav
from app.audit import denied_tool
from app.pages import PAGES
from app.query_context import ProductChoice, Query, previous_query
from app.query_router import followup, render
from app.tools import demo
from app.tools.executor import execute, preview_message

Context = dict[str, Any] | None
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Capability:
    aliases: str
    draft_field: str
    filters: frozenset[str]
    actions: frozenset[str] = frozenset({"view", "select", "filter", "editor", "draft"})


# Independent of the fields a person can edit in the ordinary inputs screen.
CAPABILITIES = {
    "capacity": Capability(
        "生产能力|产能管理|生产线|产能|产线", "daily_capacity", frozenset({"code", "products"})
    ),
    "demand": Capability("生产需求|需求管理|订单需求|订单|需求", "quantity", frozenset({"code"})),
    "calendar": Capability(
        "工作日历|开工日历|日历", "is_working", frozenset({"work_date", "is_working"})
    ),
    "priority": Capability(
        "产品优先级|产品排序|优先级", "priority", frozenset({"code", "priority"})
    ),
}
PAGES_PATTERN = "|".join(c.aliases for c in CAPABILITIES.values())
DESTINATION_NAMES = {
    "排程": "planning",
    "生产计划": "planning",
    "排程管理": "planning",
    "计划管理": "planning",
    "排程工作台": "planning",
    "报告": "reports",
    "报告中心": "reports",
    "报告管理": "reports",
    "分析报告中心": "reports",
}
OPEN = r"打开|进入|前往|跳转到?|带我去|切换到?|切到|换到|切至|转到|切回|选择月份|选择到"
LOCATE = r"定位到?|高亮|选中|找到|跳到"
FILTER = r"筛选|过滤|只看|只显示"
CLEAR = r"清除筛选|清空筛选|取消筛选|显示全部"
READ = r"查询|查一下|查一查|查看|看看|核实|回查|复查|查"
CHANGE = (
    r"修改为|调整为|调整到|改为|改成|改到|调到|设为|调为|设置为|预填(?:为|成)?|填写(?:为|成)?|填入"
)
CODE = r"[A-Z0-9][A-Z0-9_-]{0,31}"
MONTH = r"[1-9]\d{3}[年./-]\d{1,2}月?"
EDIT_HINT = rf"{CHANGE}|预填|填写|编辑|修改|调高|调低|提高|降低|更新|替换|设置|填上|填成|填为"
GUARD = r"不要|暂不|不需要|无需|不想|禁止|不允许|不用|别|取消(?!筛选)|不(?:打开|定位|切换|修改|预填|筛选|跳转)|删除|新增|添加|提交|保存|写入|落库|审批|发布|批量|执行脚本|HTTPS?:|JAVASCRIPT:"
HELP = r"怎么|如何|为什么|是否|能否|可否|可以吗|假设|假如|如果|影响|原因|分析|会怎样"
NAV_START = rf"(?:{OPEN}|{LOCATE}|{FILTER}|{CLEAR})"
QUERY = re.compile(
    rf"(?:{READ})(?:一下)?(?:{MONTH}份?的?)?"
    rf"(?:(?P<line>L\d+|(?:生产线|产线){CODE})的?(?:日产能|产能|生产能力|支持产品)"
    rf"|产品(?P<product>{CODE})的?(?P<field>生产需求|需求量?|优先级)"
    rf"|(?P<day>\d{{1,2}})[日号]的?(?:工作日历|工作状态|开工情况)"
    rf"|(?P<page>{PAGES_PATTERN}|日产能))"
    r"(?:是多少|有多少|多少)?[?]?"
)
# This specific compound request can be reduced to a single before/after card.
# Repeated identifiers MUST agree. No navigation, save or follow-up is scheduled.
CAPACITY_REVIEW = re.compile(
    rf"(?:{READ})(?P<month>{MONTH})(?P<line>L\d+)的?日产能,"
    r"(?:再)?打开生产能力页(?:面)?,(?:然后)?定位(?P=line),"
    r"(?:最后)?预填日产能为(?P<value>\d+)件?"
    rf"(?:,(?:确认后)?(?:再)?(?:{READ})(?P=line)的?日产能)?"
)


def normalize(question: str) -> str:
    text = unicodedata.normalize("NFKC", question).upper().strip(" 。！!")
    # Do not join two identifiers or quantities separated by whitespace.
    text = re.sub(r"(?<=[A-Z0-9_-])\s+(?=[A-Z0-9_-])", " ", text)
    text = re.sub(r"(?<![A-Z0-9_-])\s+|\s+(?![A-Z0-9_-])", "", text)
    text = re.sub(r"^(?:请)?(?:帮我|给我|麻烦你)?(?:先)?", "", text)
    return re.sub(r"(打开|查看|切换|定位)一下", r"\1", text)


def page_kind(name: str) -> str:
    return next(k for k, c in CAPABILITIES.items() if re.fullmatch(c.aliases, name))


def month_for(q: str, ctx: Context) -> str:
    if not ctx and not demo.MONTH.search(q):
        raise ValueError("请明确数据月份，例如 2027 年 1 月。")
    month = nav.parse_month(q, ctx)
    if not re.fullmatch(r"[1-9]\d{3}-(?:0[1-9]|1[0-2])", month):
        raise ValueError("请核对年月。")
    return month


def query_month(tid: UUID, q: str, ctx: Context) -> str:
    if not ctx and not demo.MONTH.search(q):
        previous = previous_query(tid)
        if previous:
            ctx = {
                "month": previous.month
                if isinstance(previous, ProductChoice)
                else previous.args["month"]
            }
    return month_for(q, ctx)


def query(tid: UUID, q: str, ctx: Context, match: re.Match[str]) -> str:
    args: dict[str, Any] = {"month": query_month(tid, q, ctx)}
    if match["line"]:
        kind = "capacity"
        args["line"] = re.sub("^生产线|^产线", "", match["line"])
    elif match["product"]:
        kind = "priority" if match["field"] == "优先级" else "demand"
        args["product"] = match["product"]
    elif match["day"]:
        kind = "calendar"
        args["day"] = int(match["day"])
        date.fromisoformat(f"{args['month']}-{args['day']:02}")
    else:
        kind = "capacity" if match["page"] == "日产能" else page_kind(match["page"])
    selected = Query(kind, args)
    return render(selected, execute(tid, [selected.call()])[0])


def draft_command(q: str, ctx: Context) -> tuple[str, dict[str, Any]]:
    if m := CAPACITY_REVIEW.fullmatch(q):
        q = f"{m['month']}{m['line']}日产能改为{m['value']}件"
    month = month_for(q, ctx)
    q = re.sub(r"^预填(.+?)为", r"\1改为", q)
    body = q.removeprefix("把").removeprefix("将")
    body = demo.MONTH.sub("", body, count=1) if demo.MONTH.match(body) else body
    body = body.removeprefix("把").removeprefix("将")
    body = re.sub(r"^(?:只)?生成(?:修改)?草稿[:,]?", "", body)
    body = re.sub(r"^预填(.+?)为", r"\1改为", body)
    body = re.sub(CHANGE, "改为", body)
    # Fully consume the command, including its unit. Never infer a row from focus.
    if m := re.fullmatch(r"(?:工作日历|日历)?-?(\d{1,2})[日号]?改为(休息日?|工作日|开工)", body):
        kind = "calendar"
        key = f"{month}-{int(m[1]):02}"
        date.fromisoformat(key)
        args: dict[str, Any] = {
            "month": month,
            "work_date": key,
            "is_working": m[2] in ("工作日", "开工"),
        }
    elif m := re.fullmatch(
        rf"(?P<prefix>产品|生产线|产线)?(?P<code>{CODE})的?(?P<field>需求量?|生产需求|日产能|产能|优先级)"
        r"(?:从(?P<old>\d+)件?)?改为(?P<value>\d+件?|高|中|低)",
        body,
    ):
        kind = (
            "capacity"
            if "产能" in m["field"]
            else "priority"
            if m["field"] == "优先级"
            else "demand"
        )
        if m["prefix"] and (m["prefix"] == "产品") == (kind == "capacity"):
            raise ValueError("请核对产品或产线编号。")
        args = {"month": month, "code": m["code"]}
        if kind == "priority":
            if m["old"] or m["value"] not in ("高", "中", "低"):
                raise ValueError("请指定高、中或低优先级。")
            args["priority"] = {"高": "high", "中": "medium", "低": "low"}[m["value"]]
        else:
            args["daily_capacity" if kind == "capacity" else "quantity"] = int(
                m["value"].removesuffix("件")
            )
            if m["old"]:
                args["expected"] = int(m["old"])
    else:
        raise ValueError("请一次指定一条记录、字段和新值，例如「将2027年1月L1日产能改为250件」。")
    cap = CAPABILITIES[kind]
    if "draft" not in cap.actions or set(args) - {"month", PAGES[kind]["key"], "expected"} != {
        cap.draft_field
    }:
        raise ValueError("请在业务页面手动修改该字段。")
    return f"preview_{kind}_change", args


def navigation(q: str, ctx: Context) -> nav.Navigation:
    if (
        len(re.findall(OPEN, q)) > 1
        or len(re.findall(LOCATE, q)) > 1
        or len(re.findall(FILTER, q)) > 1
    ):
        raise ValueError("请一次只打开一个页面、指定一个筛选条件和一条记录。")
    q = re.sub(r"清空筛选|取消筛选", "清除筛选", q)
    q = re.sub(r"前往|带我去|跳到(?=生产|工作|产品优先级)", "进入", q)
    q = q.replace("跳到", "定位").replace("产品排序", "产品优先级").replace("开工日历", "工作日历")
    # Reject unmatched clauses instead of silently dropping unsupported instructions.
    rest = re.sub(
        rf"{MONTH}|{CLEAR}|{OPEN}|{LOCATE}|{FILTER}|{PAGES_PATTERN}|基础数据|支持产品|产品|编号|开工日?|休息日?|工作日|页签|页面?|管理|然后|最后|再|并且|并|的|到|全部|[高中低]|[,;]|[0-9]{{1,2}}[日号]|[A-Z0-9_-]+",
        "",
        q,
    )
    if re.search(CLEAR, q) and re.search(LOCATE, q):
        raise ValueError("请将清除筛选和定位分开执行。")
    if rest or re.search(r"[A-Z0-9_-] [A-Z0-9_-]", q):
        raise ValueError("请指定一个已注册的业务页面及明确的筛选或定位条件。")
    month = nav.parse_month(q, ctx)
    cmd = nav.check(nav.Navigation.model_validate(nav.offline(q, ctx, month)), q, month)
    cap = CAPABILITIES[cmd.kind]
    actions = {"view"}
    if cmd.target:
        actions.add("select")
    if cmd.keyword:
        actions.add("filter")
        field = (
            "products"
            if "支持产品" in q
            else "is_working"
            if cmd.keyword in ("开工", "休息")
            else "priority"
            if cmd.keyword in ("高", "中", "低")
            else PAGES[cmd.kind]["key"]
        )
        if field not in cap.filters:
            raise ValueError("请核对当前页面支持的筛选字段。")
    if not actions <= cap.actions or not actions <= set(PAGES[cmd.kind]["actions"]):
        raise ValueError("请在页面中手动执行此操作。")
    return cmd


def is_change(question: str) -> bool:
    return bool(re.search(EDIT_HINT, normalize(question)))


def explanation(question: str) -> bool:
    return bool(
        re.search(HELP, question)
        and re.search(rf"{NAV_START}|{EDIT_HINT}|生成计划|生成排程|试算", question)
    )


def route(
    question: str,
    ctx: Context,
    tid: UUID,
    grants: set[str],
    usage: dict[str, int],
    *,
    schedule: bool,
) -> str | None:
    start = time.monotonic()
    original = q = normalize(question)
    rule = "fallback"
    try:
        if re.fullmatch(r"确认|取消|确认修改|取消修改", q):
            rule = "decision"
            return "请在草稿卡片上点击确认或取消。聊天文字不会提交修改。"
        if re.search(
            r"当前选中|选中了哪|选中的是|未保存|正在编辑|打开了吗|打开了什么", q
        ) and not re.search(CHANGE, q):
            return None
        safe = re.sub(r",?(?:先|暂时)?(?:不要|不|无需)(?:直接|自动)?保存$", "", q)
        if re.search(GUARD, safe) and re.search(
            rf"{NAV_START}|{EDIT_HINT}|删除|新增|提交|保存|审批|发布|写入|落库|批量", q
        ):
            rule = "blocked"
            return "未执行操作。助手仅支持查询、受控导航和单条修改草稿，保存请在业务界面确认。"
        if explanation(q):
            rule = "explain"
            return None
        if (
            not re.search(rf"{NAV_START}|{EDIT_HINT}", q)
            and re.search(r"是多少|有多少|多少[?]?$", q)
            and not re.match(READ, q)
        ):
            q = "查询" + q
        if demo.MONTH.search(q) and QUERY.fullmatch("查询" + q):
            q = "查询" + q
        if m := re.fullmatch(rf"({MONTH})哪些天开工[?]?", q):
            q = "查询" + m[1] + "工作日历"
        if re.fullmatch(rf"(?:{READ})(?:{MONTH}的?)?(?:四类|全部|所有)基础数据", q):
            rule = "query_all"
            if "inputs.read" not in grants:
                return "当前角色无权查询基础数据。"
            month = month_for(q, ctx)
            return demo.answer(tid, [{"content": month + " 四类基础数据"}], ctx)
        if pair := re.fullmatch(
            rf"(?:{READ})(?:{MONTH}份?的?)?产品({CODE})(?:和|、|与)(?:产品)?({CODE})的?(需求量?|优先级)[?]?",
            q,
        ):
            rule = "query_pair"
            if "inputs.read" not in grants:
                return "当前角色无权查询基础数据。"
            month = query_month(tid, q, ctx)
            kind = "priority" if pair[3] == "优先级" else "demand"
            queries = [Query(kind, {"month": month, "product": code}) for code in pair.group(1, 2)]
            results = execute(tid, [item.call() for item in queries])
            return "\n".join(render(item, r) for item, r in zip(queries, results, strict=True))
        if not re.search(rf"{NAV_START}|{EDIT_HINT}", q) and not QUERY.fullmatch(q):
            if not schedule:
                response = followup(tid, original, grants)
                if response is not None:
                    rule = "query_followup"
                    return response
            return None
        if (
            ctx
            and (ctx.get("dirty") or ctx.get("form") != "closed")
            and re.search(rf"{NAV_START}|{EDIT_HINT}", q)
        ):
            rule = "busy"
            return nav.ERRORS["busy"]
        dest = re.fullmatch(rf"(?:{OPEN})(.+?)(?:页面|页)?", q)
        if dest and (name := DESTINATION_NAMES.get(dest[1])):
            rule = "destination"
            if nav.DESTINATIONS[name][1] not in grants:
                return "当前角色无权查看该页面。"
            nav.dispatch(tid, nav.Destination.model_validate({"destination": name}), usage)
        if match := QUERY.fullmatch(q):
            rule = "query"
            if "inputs.read" not in grants:
                return "当前角色无权查询基础数据。"
            return query(tid, q, ctx, match)
        if re.match(NAV_START, q) and not re.search(EDIT_HINT, q):
            rule = "navigation"
            if "inputs.read" not in grants:
                return "当前角色无权查看基础数据。"
            nav.dispatch(tid, navigation(q, ctx), usage, q)
        if not re.search(EDIT_HINT, q):
            rule = "clarify"
            return "请将不同的页面操作和查询分开发送。"
        if not re.search(NAV_START, q) and schedule:
            return None
        if "inputs.write" not in grants:
            rule = "denied"
            denied_tool(tid, "prefill_form")
            return "当前角色只允许查询，请联系工作空间管理员。"
        if ctx and ctx.get("historical"):
            rule = "historical"
            return "历史版本只读，请先返回当前版本。"
        if re.fullmatch(
            rf"打开(?:{MONTH})?(?:{PAGES_PATTERN}|产品)?{CODE}的?(?:需求|优先级|产能)?编辑(?:窗口|框|表单)",
            q,
        ):
            rule = "editor"
            month = month_for(q, ctx)
            cmd = forms.validate(forms.offline(q, month, ctx), q, month, ctx)
            if "editor" not in CAPABILITIES[cmd.kind].actions or set(
                cmd.model_dump(exclude_none=True)
            ) - {"kind", "month", "target"}:
                return "请仅指定要打开的记录。"
            nav.dispatch(tid, cmd, usage, q, draft_field=CAPABILITIES[cmd.kind].draft_field)
        rule = "draft"
        name, args = draft_command(safe, ctx)
        result = execute(tid, [(name, args)])[0]
        message = preview_message(result)
        if result.get("pending") and name == "preview_calendar_change":
            message += "工作日历变更可能影响当月可用工时和排程结果。"
        if result.get("pending") and CAPACITY_REVIEW.fullmatch(safe):
            message += "已在卡片中列出原值和新值，未跳转页面或安排自动回查。"
        return message
    except ValueError as exc:
        return (
            str(exc)
            if type(exc) is ValueError and str(exc).startswith(("请", "定位日期"))
            else "请核对页面、月份、记录编号和字段值。"
        )
    finally:
        log.info(
            "turn=%s route=%s routing_ms=%d", tid, rule, round((time.monotonic() - start) * 1000)
        )
