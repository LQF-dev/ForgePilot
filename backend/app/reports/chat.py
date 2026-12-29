"""A confirmed chat card creates exactly one run. The model never enters this path."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import text

from app.planning.machine import Rejected
from app.planning.service import Decision, resume, session
from app.planning.store import Doc, Store, encode

from .analysis import Provider
from .assistant import runs
from .export import Format
from .jobs import add_steps, progress, requeue
from .models import Id, PreviewRequest, RequestModel
from .sources import build, choices

router = APIRouter(prefix="/api/v1", tags=["聊天报告"])
type SourceKey = Annotated[str, Field(min_length=1, max_length=128)]


class Selection(RequestModel):
    target: SourceKey
    baseline: SourceKey | None = None
    format: Format
    provider: Provider
    head: int = Field(gt=0)
    main: bool


class Retry(RequestModel):
    format: Format = "both"
    revision: int = Field(gt=0)
    attempts: int = Field(ge=0)


def state(store: Store, rid: str) -> Doc:
    row = (
        store.conn.execute(
            text("""SELECT r.task_id,r.operation_id,t.revision,t.status,r.provider,
    r.snapshot#>'{target,source}' AS source,r.snapshot#>'{baseline,source}' AS baseline,
    r.snapshot#>'{target,indicators,summary}' AS summary,r.snapshot#>'{delta,summary}' AS delta,j.analysis
    FROM report_run r JOIN planning_task t ON t.id=r.task_id JOIN report_job j ON j.report_id=r.id AND j.step='analysis'
    WHERE r.id=:rid AND t.user_id=:u AND t.workspace_id=:w"""),
            {"rid": rid, "u": store.user, "w": store.space},
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "报告不存在或无权访问")
    steps = progress(store, row["task_id"], rid)
    independent = row["operation_id"] is None
    status = row["status"]
    if independent:
        status = (
            "running"
            if any(j["status"] not in ("failed", "succeeded") for j in steps)
            else "failed"
            if any(j["status"] == "failed" for j in steps)
            else "completed"
        )
    return {
        **row,
        "id": rid,
        "steps": steps,
        "independent": independent,
        "status": status,
        "attempts": sum(j["total_attempts"] for j in steps),
    }


@router.get("/reports/chat/runs")
def list_runs(request: Request) -> list[Doc]:
    with session(request) as store:
        return runs(store)


@router.get("/reports/chat/runs/{rid}")
def read(request: Request, rid: Id) -> Doc:
    with session(request) as store:
        return state(store, rid)


def turn(store: Store, tid: UUID) -> Doc:
    row = (
        store.conn.execute(
            text("""SELECT t.report,t.conversation_id FROM chat_turn t
        JOIN conversation c ON c.id=t.conversation_id WHERE t.id=:tid AND c.owner_id=:u
        AND t.status='completed' AND t.report IS NOT NULL FOR UPDATE OF t"""),
            {"tid": tid, "u": store.user},
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "没有可用的报告卡片")
    return dict(row)


def remember(store: Store, tid: UUID, card: Doc) -> None:
    store.conn.execute(
        text("UPDATE chat_turn SET report=cast(:card as jsonb) WHERE id=:tid"),
        {"tid": tid, "card": encode(card)},
    )


@router.post("/turns/{tid}/report")
def submit(request: Request, tid: UUID, body: Selection) -> Doc:
    with session(request, write=True) as store:
        store.source_turn = tid
        row = turn(store, tid)
        card = row["report"]
        if card["action"] != "create":
            raise Rejected("这张卡片只能查看已有报告")
        if card.get("rid"):
            if card.get("selection") != body.model_dump():
                raise Rejected("这张卡片已经提交，请重新提问")
            return state(store, card["rid"])
        options = {s["key"]: s for s in choices(store)}
        target = options.get(body.target)
        base = options.get(body.baseline) if body.baseline else None
        if not target or (body.baseline and not base):
            raise HTTPException(404, "报告来源不可用")
        if body.baseline == body.target:
            raise Rejected("目标和基准请选择不同来源")
        if body.head != target["head"] or body.main != target["main"]:
            raise Rejected("计划状态已变化，请刷新并重新核对报告来源")
        refs = PreviewRequest.model_validate(
            {"target": target["ref"], "baseline": base["ref"] if base else None}
        )
        if body.main:
            result = resume(
                store,
                target["task_id"],
                Decision(
                    conversation_id=row["conversation_id"],
                    expected_revision=body.head,
                    action="export",
                    baseline=refs.baseline,
                    format=body.format,
                    provider=body.provider,
                ),
            )
            rid = result["state"]["pending"]["operation_id"]
        else:
            rid = uuid4().hex
            snapshot = build(store, refs)
            store.conn.execute(
                text("""INSERT INTO report_run(id,task_id,task_revision,snapshot,provider)
                VALUES(:rid,:t,:r,cast(:snap as jsonb),:provider)"""),
                {
                    "rid": rid,
                    "t": target["task_id"],
                    "r": target["revision"],
                    "snap": encode(snapshot),
                    "provider": body.provider,
                },
            )
            add_steps(store, rid, body.format)
        from app.audit import record

        record(
            store.conn,
            store.user,
            "report.submit",
            rid,
            trace=tid,
            task_id=target["task_id"],
            format=body.format,
        )
        remember(store, tid, {**card, "rid": rid, "selection": body.model_dump()})
        return state(store, rid)


@router.post("/turns/{tid}/report/link/{rid}")
def link(request: Request, tid: UUID, rid: Id) -> Doc:
    with session(request, write=True) as store:
        card = turn(store, tid)["report"]
        if card["action"] == "create":
            raise Rejected("生成卡片不能替换已提交的任务")
        result = state(store, rid)
        remember(store, tid, {**card, "rid": rid})
        return result


@router.post("/turns/{tid}/report/{rid}/retry")
def retry(request: Request, tid: UUID, rid: Id, body: Retry) -> Doc:
    with session(request, write=True) as store:
        store.source_turn = tid
        row = turn(store, tid)
        if row["report"].get("rid") != rid:
            raise Rejected("当前卡片已切换，请刷新")
        current = state(store, rid)
        if current["status"] != "failed" or current["attempts"] != body.attempts:
            raise Rejected("报告状态已变化，请重新读取")
        if current["independent"]:
            requeue(store, rid, body.format)
        else:
            resume(
                store,
                current["task_id"],
                Decision(
                    conversation_id=row["conversation_id"],
                    action="retry",
                    format=body.format,
                    expected_revision=body.revision,
                ),
            )
        return state(store, rid)
