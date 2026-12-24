"""Validate the whole plan before the first action. Resume under the turn lock."""

import re
from typing import Any, Never
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import forms, planner
from app import navigation as nav
from app.db import engine, verify_target
from app.events import emit
from app.inputs.service import read_rows, scope
from app.inputs.versions import current, lock_space
from app.pages import PAGES
from app.tools import demo
from app.tools.executor import parse_calls, summarize
from app.tools.registry import REGISTRY

State = dict[str, Any]


def guard(q: str, ctx: State | None) -> None:
    if ctx and (ctx["historical"] or ctx["form"] != "closed"):
        raise ValueError("请先关闭表单并返回当前版本。")
    safe = re.sub(
        r"(?:先|暂时)?(?:不要|不需要|不|别|无需)(?:自动|直接)?(?:保存|提交|落库)|(?:我|用户|人工)?确认(?:保存|修改)?后",
        "",
        q,
    )
    if re.search(
        "提交|保存|写入|删除|新增|添加|执行脚本|https?:|javascript:|不要|不用|禁止|取消|别再|不允许|无需|如果|否则|生成计划|排产|导出|报告|发送|批量",
        safe,
    ):
        raise ValueError("请仅安排查询、页面操作或单条预填。保存需要你在窗口中确认。")


def compile_plan(parts: list[str], raw: Any, ctx: State | None) -> list[State]:
    proposals = planner.Plan.model_validate(raw).steps
    if len(proposals) != len(parts):
        raise ValueError("请核对步骤数量。")
    steps: list[State] = []
    prior = (ctx or {}).get("kind")
    month = (ctx or {}).get("month")
    target = forms.selection(ctx) or ""
    edited = False
    filters: State = {}
    for i, (part, p) in enumerate(zip(parts, proposals, strict=True)):
        if p.source != i + 1 or p.depends_on != i:
            raise ValueError("请按顺序描述步骤，依赖关系无效。")
        if p.op == "unsupported" or p.op != planner.operation(part):
            raise ValueError(f"请明确第 {i + 1} 步要查询、操作页面还是预填。")
        if edited and p.op != "query":
            raise ValueError("请只安排一次编辑，确认后只能接查询。")
        kind = p.kind
        if planner.infer(part, prior) != kind:
            raise ValueError(f"请核对第 {i + 1} 步的业务页签。")
        context = {"month": month, "kind": kind} if month else None
        m = nav.parse_month(part, context)
        if m != month or kind != prior:
            target = ""
            filters = {}
        month, prior = m, kind
        title = PAGES[kind]["title"]
        if p.op == "query":
            if len(set(re.findall(r"[A-Z][A-Z0-9_-]*", part.upper()))) > 1:
                raise ValueError("请每步只指定一个查询对象。")
            body = re.sub(r"\d{4}[-./]\d{1,2}[-./](\d{1,2})", r"\1日", part)
            body = demo.MONTH.sub("", body)
            body = re.sub(r"\d{1,2}月", "", body)
            if (
                target
                and re.search("它|这条|该行|当前选中|刚才|这条记录", body)
                and not re.search("[a-zA-Z]", body)
            ):
                body += " " + (target[-2:] + "日" if kind == "calendar" else target)
            calls = demo.extract(f"{m} {title} {body}")
            if len(calls) != 1 or REGISTRY[calls[0][0]].kind != kind:
                raise ValueError("请每步查询一类数据。")
            name, _, args = parse_calls(calls)[0]
            if "day" in args:
                summarize(kind, args, [])
            target = args.get("line" if kind == "capacity" else "product", "")
            if "day" in args:
                target = f"{m}-{args['day']:02}"
        elif p.op == "navigate":
            if target and re.search("定位它|定位这条|高亮它|选中它|打开它", part):
                part += " " + target
            command = nav.check(
                nav.Navigation.model_validate(nav.offline(part, {"kind": kind}, m)), part, m
            )
            if command.kind != kind:
                raise ValueError("请核对导航目标。")
            name = "navigate_page"
            args = command.model_dump(exclude_defaults=True)
            if command.keyword and kind == "capacity" and re.search("支持|可生产|能生产", part):
                args["products_only"] = True
            if command.keyword:
                filters = {k: args[k] for k in ("keyword", "products_only") if k in args}
            elif command.target:
                args.update(filters)
            else:
                filters = {}
            target = command.target
        else:
            edited = True
            body = re.sub("调整为|调到|改成|修改为|改为|设为", "填写为", part)
            # Bind an omitted edit target only to the preceding explicit record.
            if target and not re.search(
                r"[A-Za-z]|\d+\s*(?:日(?!产)|号)|\d{4}-\d\d-\d\d", body.split("支持产品")[0]
            ):
                body = target + " " + body
            body = title + " " + body
            if "修改" in body and not re.search("填|编辑", body):
                raise ValueError("请明确要填写的新值。")
            cmd = forms.validate(forms.offline(body, m, None), body, m, None)
            if cmd.kind != kind:
                raise ValueError("请明确编辑的对象。")
            name = "prefill_form"
            args = cmd.model_dump(exclude_none=True)
            target = cmd.target
        verb = "定位" if target else "筛选" if args.get("keyword") else "打开"
        label = {"query": "查询", "navigate": verb, "edit": "编辑"}[p.op] + title
        if target:
            label += " · " + target
        if args.get("keyword"):
            label += " · 筛选 " + args["keyword"]
        steps.append(
            {"label": label, "name": name, "args": args, "depends_on": i, "status": "pending"}
        )
    return steps


def latest(conn: Connection, tid: UUID) -> State | None:
    state: State | None = conn.scalar(
        text(
            """SELECT payload FROM turn_event WHERE turn_id=:t AND kind='plan.state' ORDER BY seq DESC LIMIT 1"""
        ),
        {"t": tid},
    )
    return state


def attach_plan(conn: Connection, tid: UUID, card: State, state: State) -> None:
    card["plan"] = state
    card["tool_events"] = list(
        conn.scalars(
            text(
                """SELECT payload FROM turn_event WHERE turn_id=:t AND kind IN ('tool.start','tool.result') ORDER BY seq"""
            ),
            {"t": tid},
        )
    )


def publish(conn: Connection, tid: UUID, state: State) -> None:
    emit(conn, tid, "plan.state", state)


def stop(state: State, reason: str) -> None:
    state["message"] = reason
    for s in state["steps"]:
        if s["status"] in ("waiting", "confirm"):
            s["status"] = "failed"
        elif s["status"] == "pending":
            s["status"] = "skipped"


def advance(conn: Connection, tid: UUID, state: State) -> bool:
    """Return True if a browser receipt is now required."""
    owner = conn.scalar(
        text(
            "SELECT c.owner_id FROM conversation c JOIN chat_turn t ON c.id=t.conversation_id WHERE t.id=:t"
        ),
        {"t": tid},
    )
    for i, s in enumerate(state["steps"]):
        if s["status"] == "done":
            continue
        if s["status"] != "pending" or (i and state["steps"][i - 1]["status"] != "done"):
            raise ValueError("步骤状态无效")
        name, args = s["name"], s["args"]
        sid = str(uuid4())
        s.update(status="waiting", id=sid)
        from app.rbac import require

        require(conn, owner, "inputs.write")
        params = scope(conn, str(owner), args["month"])
        lock_space(conn, params)
        version = current(conn, params)
        versions = state.setdefault("versions", {})
        if versions.setdefault(args["month"], version) != version:
            stop(state, "当月数据已发生变化，请刷新后重新发起任务。")
            return False
        if name in REGISTRY:
            kind = REGISTRY[name].kind
            emit(conn, tid, "tool.start", {"id": sid, "name": name, "args": args})
            result = summarize(kind, args, read_rows(conn, params, kind))
            s["result"] = demo.render(kind, result)
            if not result["matched"]:
                result["error"] = s["result"]
                stop(state, f"第 {i + 1} 步未找到记录，后续步骤已停止。")
            else:
                s["status"] = "done"
            emit(conn, tid, "tool.result", {"id": sid, "result": result})
            if not result["matched"]:
                return False
            if i + 1 < len(state["steps"]):
                publish(conn, tid, state)
            continue
        if name == "prefill_form":
            try:
                args = forms.prepare(conn, tid, forms.Edit.model_validate(args))
            except ValueError as exc:
                stop(state, str(exc) if type(exc) is ValueError else "表单校验未通过")
                return False
        publish(conn, tid, state)
        action = {"id": sid, "args": args, "planned": True}
        emit(conn, tid, "tool.start", {**action, "name": name})
        emit(conn, tid, "page.action", action)
        return True
    last = state["steps"][-1]
    state["message"] = "已按顺序完成全部步骤。"
    if last["name"] == "navigate_page":
        state["message"] += " " + last["result"]
    return False


def finish(conn: Connection, tid: UUID, state: State) -> None:
    publish(conn, tid, state)
    nav.finish(conn, tid, state["message"])


def start(tid: UUID, steps: list[State], usage: dict[str, int]) -> Never:
    with engine.begin() as conn:
        verify_target(conn)
        if not conn.scalar(
            text("UPDATE chat_turn SET tokens=:n WHERE id=:t AND status='streaming' RETURNING id"),
            {"t": tid, "n": usage.get("total")},
        ):
            raise ValueError("任务已停止")
        ctx = conn.scalar(text("SELECT page_context FROM chat_turn WHERE id=:t"), {"t": tid})
        state: State = {
            "steps": steps,
            "message": "按顺序执行中",
            "versions": {ctx["month"]: ctx["version"]} if ctx else {},
        }
        publish(conn, tid, state)
        if not advance(conn, tid, state):
            finish(conn, tid, state)
    raise nav.AwaitPage


def receipt(conn: Connection, tid: UUID, action: State, answer: str, outcome: str) -> None:
    state = latest(conn, tid)
    if not state:
        raise ValueError("缺少计划")
    step = next(
        s for s in state["steps"] if s.get("id") == action["id"] and s["status"] == "waiting"
    )
    step["result"] = answer
    if outcome != "ok":
        stop(state, answer + " 后续步骤已停止。")
    elif action["args"].get("edit"):
        step["status"] = "confirm"
        state["message"] = answer
    else:
        step["status"] = "done"
        if advance(conn, tid, state):
            return
    finish(conn, tid, state)


def decide(conn: Connection, tid: UUID, status: str) -> State | None:
    state = latest(conn, tid)
    if not state:
        return None
    for s in state["steps"]:
        if s["status"] != "confirm":
            continue
        if status == "applied":
            s.update(status="done", result="已确认保存")
            # A confirmed edit intentionally advances this one month by exactly one.
            state["versions"][s["args"]["month"]] += 1
            advance(conn, tid, state)
        else:
            s.update(status="failed", result="未保存")
            stop(state, "修改未生效，后续步骤已停止。")
        publish(conn, tid, state)
        break
    return state
