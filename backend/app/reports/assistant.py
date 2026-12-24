"""Select references from the owner's history. A model cannot execute an export."""

import re
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from app.db import engine, verify_target
from app.events import emit
from app.planning.store import Doc, Store, encode
from app.tools.demo import MONTH

from .export import Format
from .sources import choices

PROMPT = """只调用一次 propose_report，提出报告操作，不能执行、确认或修改计划。
action 为 create 生成或比较报告，inspect 查看进度、摘要、历史，download 下载，retry 重试。
source 为 formal 正式计划、candidate 候选、trial 私有试算或 auto 未指定。
format 为 xlsx、pdf 或 both，未指定选 both。comparison 表示是否对比。不要猜测编号。"""


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["create", "inspect", "download", "retry"]
    source: Literal["auto", "formal", "candidate", "trial"] = "auto"
    format: Format = "both"
    comparison: bool = False


def definition(claude: bool) -> Doc:
    spec = {
        "name": "propose_report",
        "description": "选择报告来源，提议生成、对比、查看、重试或下载。",
    }
    schema = Proposal.model_json_schema()
    if claude:
        return {**spec, "input_schema": schema}
    return {"type": "function", "function": {**spec, "parameters": schema}}


def intent(q: str, tid: UUID) -> bool:
    if re.search(r"报告|报表|PDF|Excel|xlsx|导出.{0,12}(计划|方案|试算|排程)", q, re.IGNORECASE):
        return True
    if re.search("排程|生产计划|排产|页面|约束|需求|工作日历|优先级", q):
        return False
    if not re.search("进度|重试|下载|摘要|补生成|上一版|生成好了吗", q):
        return False
    with engine.connect() as conn:
        verify_target(conn)
        return bool(
            conn.scalar(
                text("""SELECT report IS NOT NULL FROM chat_turn WHERE conversation_id=
            (SELECT conversation_id FROM chat_turn WHERE id=:id) AND status='completed'
            ORDER BY created_at DESC LIMIT 1"""),
                {"id": tid},
            )
        )


def offline(q: str) -> Proposal:
    action: Literal["create", "inspect", "download", "retry"] = "create"
    if re.search("重试|重做|补生成|重新尝试", q):
        action = "retry"
    elif "下载" in q and not re.search("生成并|制作|对比|比较|生成.{0,20}并下载", q):
        action = "download"
    elif re.search(
        "进度|状态|生成好了吗|查看|查询|打开|恢复|历史报告|到哪|看一下|上次|之前的|列表|有哪些|列出|报告中心",
        q,
    ) and not re.search("对比|比较|导出|重新生成", q):
        action = "inspect"
    x = bool(re.search("excel|xlsx|电子表格", q, re.IGNORECASE))
    p = "pdf" in q.lower()
    return Proposal(
        action=action,
        format="both" if x == p else "xlsx" if x else "pdf",
        source="trial"
        if "私有试算" in q
        else "candidate"
        if re.search("候选|试算|方案", q)
        else "formal"
        if "正式" in q
        else "auto",
        comparison=bool(re.search("对比|比较|差异|上一版|上个版本|上一个版本|基准", q)),
    )


def version_numbers(q: str) -> list[int]:
    return [
        int(a or b)
        for a, b in re.findall(r"(?:v|版本)\s*(\d{1,9})|第\s*(\d{1,9})\s*版", q, re.IGNORECASE)
    ]


def month_of(q: str) -> str | None:
    months = {f"{y}-{int(m):02}" for y, m in MONTH.findall(q)}
    if len(months) == 1:
        return next(iter(months))
    return None


def resolve(
    options: list[Doc], q: str, proposal: Proposal, anchor: Doc | None
) -> tuple[Doc | None, Doc | None]:
    month = month_of(q)
    if len(set(MONTH.findall(q))) > 1:
        return None, None
    pool = [s for s in options if not month or s["month"] == month]
    if not month:
        m = re.search(r"(?<!\d)(\d{1,2}|十一|十二|[一二三四五六七八九十])月", q)
        if m:
            value = (
                int(m[1])
                if m[1].isdigit()
                else "一二三四五六七八九十".index(m[1]) + 1
                if len(m[1]) == 1
                else (11 if m[1] == "十一" else 12)
            )
            pool = [s for s in pool if s["month"].endswith(f"-{value:02}")]
        elif re.search("上月|本月|下月|这个月", q):
            return None, None
        elif anchor:
            pool = [s for s in pool if s["task_id"] == anchor["id"]]
    versions = version_numbers(q)
    if len(versions) > 2:
        return None, None
    baseline_match = re.search(
        r"(?:v|版本|第)\s*(\d{1,9})版?\s*(?:作|当|为|作为)基准", q, re.IGNORECASE
    )
    if len(versions) == 2 and baseline_match and int(baseline_match[1]) == versions[0]:
        versions.reverse()
    baseline_only = bool(
        len(versions) == 1
        and proposal.comparison
        and (
            baseline_match
            or re.search(
                r"(?:与|和|跟|对比|比较|基准(?:为|是)?)\s*(?:正式(?:计划)?)?\s*(?:v|版本|第)\s*\d",
                q,
                re.IGNORECASE,
            )
        )
    )
    formal = [s for s in pool if s["version"]]
    target = None
    if proposal.source in ("candidate", "trial") and not re.search(
        "正式.*(?:和|与|对比|比较|跟).*(候选|试算)", q
    ):
        candidates = [
            s for s in pool if not s["version"] and (proposal.source != "trial" or s["simulation"])
        ]
        if rev := re.search(r"r(\d{1,9})", q, re.IGNORECASE):
            candidates = [s for s in candidates if s["revision"] == int(rev[1])]
        letter = re.search(r"方案\s*([ABC])", q, re.IGNORECASE)
        if letter and len({(s["task_id"], s["revision"]) for s in candidates}) == 1:
            candidates = candidates[ord(letter[1].upper()) - 65 : ord(letter[1].upper()) - 64]
        if len(candidates) == 1:
            target = candidates[0]
    else:
        matches = (
            [s for s in formal if s["version"] == versions[0]]
            if versions and not baseline_only
            else [
                s
                for s in formal
                if s["current"] or (anchor and not month and s["task_id"] == anchor["id"])
            ]
        )
        if len(matches) == 1:
            target = matches[0]
        elif not formal and not versions and len(pool) == 1 and proposal.source == "auto":
            target = pool[0]
    base = None
    if target and proposal.comparison:
        if target["version"] and re.search("候选|试算", q):
            candidates = [s for s in options if not s["version"] and s["month"] == target["month"]]
            if rev := re.search(r"r(\d{1,9})", q, re.IGNORECASE):
                candidates = [s for s in candidates if s["revision"] == int(rev[1])]
            return target, candidates[0] if len(candidates) == 1 else None
        v = versions[-1] if len(versions) > 1 or baseline_only else (target["version"] or 0) - 1
        base = next(
            (
                s
                for s in options
                if s["month"] == target["month"] and s["version"] == v and s["key"] != target["key"]
            ),
            None,
        )
    return target, base


def runs(store: Store) -> list[Doc]:
    return [
        dict(row)
        for row in store.conn.execute(
            text("""SELECT r.id,r.task_id,r.created_at,
        r.snapshot#>>'{target,source,month}' AS month,
        r.snapshot#>>'{target,source,plan_version}' AS version,
        r.snapshot#>>'{target,source,input_id}' AS input_id,
        r.operation_id IS NULL AS independent,
        (SELECT array_agg(j.step ORDER BY j.step) FROM report_job j WHERE j.report_id=r.id AND step<>'analysis') AS formats
        FROM report_run r JOIN planning_task t ON t.id=r.task_id
        WHERE t.user_id=:u AND t.workspace_id=:w ORDER BY r.created_at DESC"""),
            {"u": store.user, "w": store.space},
        ).mappings()
    ]


def propose(tid: UUID, q: str, proposal: Proposal) -> str:
    rule = offline(q)
    if re.search("不要|不用|取消|暂不|如何|为什么|怎么|是否|别再", q):
        return "未提交报告。可发送「生成2027年1月排程报告」核对来源，或「查看报告进度」。"
    if re.search(
        "改为|修改需求|修改约束|确认计划|确认正式计划",
        q.replace("已确认正式计划", "").replace("已确认计划", ""),
    ):
        return "请先单独完成约束修改或计划确认，再选择报告来源。"
    data = proposal.model_dump()
    if re.search("下载|重试|补生成|进度|生成|导出|比较|对比", q):
        data["action"] = rule.action
    if re.search("excel|pdf|xlsx", q, re.IGNORECASE):
        data["format"] = rule.format
    if rule.source != "auto":
        data["source"] = rule.source
    data["comparison"] = proposal.comparison or rule.comparison
    proposal = Proposal.model_validate(data)
    with engine.begin() as conn:
        verify_target(conn)
        row = conn.execute(
            text("""SELECT t.conversation_id,t.schedule_ref,c.owner_id FROM chat_turn t
            JOIN conversation c ON c.id=t.conversation_id WHERE t.id=:id AND t.status='streaming' FOR UPDATE OF t"""),
            {"id": tid},
        ).first()
        if not row:
            raise HTTPException(404)
        from app.rbac import require

        require(conn, row.owner_id, "reports.generate")
        store = Store(conn, str(row.owner_id))
        card: Doc = {**data, "rid": None, "month": month_of(q)}
        if proposal.action == "create":
            options = choices(store)
            target, base = resolve(options, q, proposal, row.schedule_ref)
            card.update(
                target=target["key"] if target else None,
                baseline=base["key"] if base else None,
                head=target["head"] if target else None,
                main=target["main"] if target else False,
                provider="deepseek"
                if re.search(r"DeepSeek|AI\s*(分析|摘要|总结)|智能摘要|大模型", q, re.IGNORECASE)
                and "本地" not in q
                else "demo",
            )
            if not options:
                answer = "尚无可用排程。请先生成候选方案，正式报告需要先由你确认计划。"
            elif not target or (proposal.comparison and not base):
                answer = "未能唯一确定目标或对比基准，请在卡片选择对应版本。尚未生成文件。"
            else:
                answer = "请核对目标、基准和摘要方式。点击生成后开始后台处理。"
        else:
            previous = conn.scalar(
                text("""SELECT report->>'rid' FROM chat_turn WHERE conversation_id=:c AND status='completed'
            AND report->>'rid' IS NOT NULL ORDER BY created_at DESC LIMIT 1"""),
                {"c": row.conversation_id},
            )
            versions = version_numbers(q)
            items = [
                i
                for i in runs(store)
                if (not card["month"] or i["month"] == card["month"])
                and (not versions or i["version"] == str(versions[0]))
            ]
            if row.schedule_ref and not previous and not card["month"] and not versions:
                items = [i for i in items if i["task_id"] == row.schedule_ref["id"]]
            if proposal.format != "both" and proposal.action in ("download", "retry"):
                items = [i for i in items if proposal.format in i["formats"]]
            ids = [i["id"] for i in items]
            card["rid"] = (
                previous
                if previous in ids
                else ids[0]
                if len(ids) == 1 and (not previous or card["month"] or versions)
                else None
            )
            answer = (
                "以下展示已保存的报告，重试需要点击确认。"
                if card["rid"]
                else "请选择要查看的报告。如未生成，请先提交报告。"
            )
        emit(
            conn,
            tid,
            "tool.start",
            {
                "id": str(tid),
                "name": "propose_report",
                "args": {
                    **data,
                    "month": card["month"],
                    "target": card.get("target"),
                    "baseline": card.get("baseline"),
                    "report_id": card.get("rid"),
                },
            },
        )
        conn.execute(
            text("UPDATE chat_turn SET report=cast(:card as jsonb) WHERE id=:id"),
            {"card": encode(card), "id": tid},
        )
        emit(conn, tid, "tool.result", {"id": str(tid), "result": {"summary": answer}})
        return answer
