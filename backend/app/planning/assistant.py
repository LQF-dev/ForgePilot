"""A provider may propose a schedule action. Only a signed-in user may execute it."""

import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.command_router import draft_command, normalize
from app.db import engine, verify_target
from app.events import emit
from app.inputs.drafts import preview
from app.inputs.service import scope
from app.inputs.versions import current
from app.tools import demo
from app.tools.executor import parse_calls

from .machine import Rejected
from .store import Doc, Store, encode

PROMPT = """仅调用一次 propose_schedule 提议排程操作，不能提交计划、确认、保存或取消。
生成新计划 start，按当前输入重算 regenerate，私有试算 trial，调整约束 change，
从历史 rN 分支 fork，选择方案 select，核对正式计划 review，刷新生效输入 sync，查看进度和对比 inspect。
修改或假设新值时必须选 change。changes 只填写本句明确给出的修改，规范化为
产品A需求改为350件、L1日产能改为250件、产品A优先级改为高、3日改为开工，仅限一条，不含月份。
没有修改时 changes 为空。禁止添加目标、月份、数值、操作。"""


class Anchor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern="^[a-f0-9]{32}$")
    revision: int = Field(gt=0, le=9223372036854775807)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal[
        "start", "regenerate", "trial", "change", "fork", "select", "review", "sync", "inspect"
    ]
    changes: list[str] = Field(default_factory=list, max_length=1)


def definition(claude: bool) -> Doc:
    spec = {"name": "propose_schedule", "description": "提议一个排程动作，交给用户核对。"}
    schema = Proposal.model_json_schema()
    if claude:
        return {**spec, "input_schema": schema}
    return {"type": "function", "function": {**spec, "parameters": schema}}


def intent(q: str) -> bool:
    return bool(
        re.search(
            r"试算|排程|排产|重排|重算|重新生成|生产计划|生成.{0,18}计划|方案\s*[ABC一二三123]|选择方案|对比方案|比较方案|确认方案|确认计划|正式计划|历史分支|创建分支|新建分支|从.{0,15}分支|刷新输入|刷新约束|调整约束|修改约束|继续计划",
            q,
            re.IGNORECASE,
        )
    )


def linked_change(tid: UUID, q: str) -> bool:
    if not re.search(r"改为|改成|改到|设置为|设为|调整为|确认$|重新生成|创建分支", q) or re.search(
        "打开|定位|筛选|预填|窗口", q
    ):
        return False
    with engine.connect() as conn:
        verify_target(conn)
        return bool(
            conn.scalar(
                text(
                    "SELECT schedule_ref IS NOT NULL AND page_context IS NULL FROM chat_turn WHERE id=:tid"
                ),
                {"tid": tid},
            )
        )


def offline(q: str) -> Proposal:
    if re.search(r"改为|改成|改到|调到|设为|调为|调整为|设置为|修改为|调整约束|修改约束", q):
        body = demo.MONTH.sub("", q).strip(" ，,:：").removeprefix("先")
        body = re.sub(
            r"^(?:请)?(?:帮我)?(?:先|仅|只)?(?:试算|排程|修改约束|调整约束|排产)[，,:：\s]*",
            "",
            body.strip(),
        )
        body = re.sub(
            r"[，,。；\s]*(?:然后|再|并|后)?(?:试算|重新生成|重新排程|重新排产|重排|重算|生成计划).*$",
            "",
            body,
        )
        return Proposal(action="change", changes=[body.strip()] if body.strip() else [])
    if "分支" in q:
        return Proposal(action="fork")
    if re.search("确认|发布|提交|保存", q) and "试算" not in q:
        return Proposal(action="review")
    if re.search("查看|进度|对比|比较|恢复|继续|查询|结果|状态", q):
        return Proposal(action="inspect")
    if "试算" in q:
        return Proposal(action="trial")
    if re.search("刷新约束|刷新输入|最新约束|最新输入", q):
        return Proposal(action="sync")
    if re.search("重新生成|重排|重算|重新排程|重新排产", q):
        return Proposal(action="regenerate")
    if re.search("选|采用|使用方案", q):
        return Proposal(action="select")
    if "当前" in q:
        return Proposal(action="inspect")
    return Proposal(action="start")


def month_of(q: str) -> str | None:
    months = {f"{y}-{int(m):02}" for y, m in demo.MONTH.findall(q)}
    if len(months) > 1 or re.search(
        r"下个?月|上个?月|本月|(?<!\d)\d{1,2}月", demo.MONTH.sub("", q)
    ):
        raise Rejected("请明确一个年月，例如 2027 年 1 月。")
    return next(iter(months), None)


def propose(tid: UUID, q: str, proposal: Proposal) -> str:
    check = re.sub("不要保存|不保存|暂不保存", "", q) if "试算" in q else q
    if re.search(r"不要|不需要|取消|别再|暂不|如何|为什么|怎么|是否", check):
        return "未执行操作。可以发送「查看排程进度」或「试算2027年1月」。正式保存必须点击确认。"
    action = proposal.action
    if action != "change" and (proposal.changes or re.search("改为|改成|设置为|调整为", q)):
        raise Rejected("未能完整识别约束改动，请明确记录和新值再试算。")
    if action == "change" and (
        len(proposal.changes) != 1
        or proposal != offline(q)
        or re.search(r"(?:试算|重新排程|重新排产|重排|重算|生成计划).+(?:改|填|调整|设为)", q)
    ):
        raise Rejected("请一次明确指定一条约束及新值，再进行试算。")
    if action == "change" and not re.search("改|调|设|假如|如果|增加|减少|变|提高|降低|换成", q):
        raise Rejected("请明确要修改的约束及目标值。")
    month = month_of(q)
    with engine.begin() as conn:
        verify_target(conn)
        row = conn.execute(
            text("""SELECT t.schedule_ref,c.owner_id FROM chat_turn t
            JOIN conversation c ON c.id=t.conversation_id WHERE t.id=:tid AND t.status='streaming'
            FOR UPDATE OF t"""),
            {"tid": tid},
        ).first()
        if not row:
            return "会话已结束。"
        from app.rbac import require

        require(conn, row.owner_id, "tasks.write")
        store = Store(conn, str(row.owner_id), write=True)
        ref = row.schedule_ref
        fresh = action == "start" and (month or not ref or "新建" in q)
        if fresh:
            ref = None
        task = store.load(ref["id"]) if ref else None
        if task and task.revision != ref["revision"]:
            raise Rejected("任务版本已变化。请刷新排程卡片，核对最新选择后再提问。")
        if task and month and task.state.month != month:
            if action in ("trial", "change"):
                task = None
            else:
                raise Rejected("当前任务与指定月份不同，请明确新建排程或切换任务。")
        month = month or (task.state.month if task else None)
        if not month:
            raise Rejected("请先指定月份，例如「生成2027年1月生产计划」，或从工作台继续一项任务。")
        if not task and action not in ("start", "trial", "change"):
            raise Rejected("当前会话还没有对应任务，请先从排程工作台选择任务并转到聊天。")
        if task and action == "start":
            action = "regenerate"
        params = scope(conn, store.user, month)
        v = current(conn, params)
        plan: Doc = {
            "action": action,
            "month": month,
            "version": v,
            "task_id": task.id if task else None,
            "revision": task.revision if task else 0,
            "handled": False,
        }
        answer = "请核对卡片，点击后才会开始计算。"
        if (
            task
            and action in ("change", "trial", "sync", "regenerate")
            and (task.status != "waiting" or task.state.plan_id)
        ):
            raise Rejected(
                "此任务暂时不能调整。计算中请稍候，已确认或已结束的任务请从历史版本创建分支。"
            )
        if action == "fork" and task:
            rev = re.search(r"(?:r\s*|版本\s*|第\s*)(\d+)", q, re.IGNORECASE)
            if not rev or not 0 < int(rev[1]) <= task.revision:
                raise Rejected("请指定可用的历史版本，例如「从 r3 创建分支」。")
            plan["parent_revision"] = int(rev[1])
            answer = "分支继承历史月份和策略，不复制正式计划或选择。原任务会保留。"
        elif action == "change":
            if not proposal.changes:
                raise Rejected("请说明目标和新值，例如「把产品A需求改为350件再试算」。")
            require(conn, row.owner_id, "inputs.write")

            calls = [draft_command(normalize(proposal.changes[0]), {"month": month})]
            parsed = parse_calls(calls)
            for _, kind, args in parsed:
                if kind == "calendar":
                    day = int(args["work_date"][-2:])
                    if not re.search(rf"(?<![0-9])0?{day}(?:日|号)", q) or not re.search(
                        "开工|工作日" if args["is_working"] else "休息", q
                    ):
                        raise Rejected("请明确日期和开工或休息状态。")
                if (
                    kind == "priority"
                    and {"high": "高", "medium": "中", "low": "低"}[args["priority"]] not in q
                ):
                    raise Rejected("请明确优先级高、中或低。")
                if args["month"] != month:
                    raise Rejected("请一次只调整一个月份。")
                for k, value in args.items():
                    if k not in ("month", "work_date", "priority", "is_working") and not re.search(
                        rf"(?<![A-Za-z0-9]){re.escape(str(value))}(?![A-Za-z0-9])", q, re.IGNORECASE
                    ):
                        raise Rejected("目标或数值与原话不一致，请明确编号及新值。")
            result = preview(conn, tid, params, [(kind, args) for _, kind, args in parsed])
            if result.get("error"):
                raise Rejected(result["error"])
            answer = "已准备约束草稿。可以先用私有副本试算，或核对差异后保存并重算。"
        elif action == "select" and task:
            match = re.search(r"方案\s*([ABC123一二三])|第([123一二三])套", q.upper())
            if not match:
                raise Rejected("请明确方案字母，例如「选择方案 B」。")
            symbol = match[1] or match[2]
            index = next(s.index(symbol) for s in ("ABC", "123", "一二三") if symbol in s)
            if index >= len(task.state.candidate_ids):
                raise Rejected("当前没有这套候选，请先查看方案对比。")
            plan["candidate"] = task.state.candidate_ids[index]
            answer = f"请核对方案 {chr(65 + index)}。选择只记录偏好，正式计划需另外确认。"
        elif action == "review":
            answer = "聊天文字不能提交正式计划。请先选中候选，再点击卡片核对。试算必须切回生效输入并重算。"
        elif action == "inspect":
            answer = "以下是当前任务。点击工作台可以查看每日产量和操作时间线。"
        elif action == "trial":
            answer = "将使用本月生效输入的私有副本，不修改基础数据，也不能直接确认正式计划。"
        trace = str(tid)
        emit(
            conn,
            tid,
            "tool.start",
            {
                "id": trace,
                "name": "propose_schedule",
                "args": {"month": month, "action": action, "revision": plan["revision"]},
            },
        )
        conn.execute(
            text("UPDATE chat_turn SET schedule=cast(:p as jsonb) WHERE id=:tid"),
            {"p": encode(plan), "tid": tid},
        )
        emit(conn, tid, "tool.result", {"id": trace, "result": {"summary": answer}})
        return answer
