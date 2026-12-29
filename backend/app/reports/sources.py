"""Resolve exact history references. Never select a month head or rerun a strategy."""

from datetime import UTC, datetime

from fastapi import HTTPException
from pydantic import TypeAdapter
from sqlalchemy import text

from app.planning.models import Task
from app.planning.store import Doc, Store, encode
from app.scheduling.inputs import freeze
from app.scheduling.validation import Allocation, InvalidPlan, validate

from .metrics import calculate, compare
from .models import PlanRef, PreviewRequest, Reference, ReportData, Section, Source

ALLOCATIONS = TypeAdapter(tuple[Allocation, ...])


def read_section(store: Store, ref: Reference) -> Section:
    params = {"user": store.user, "space": store.space, **ref.model_dump()}
    plan_version = None
    plan_month = None
    if isinstance(ref, PlanRef):
        plan = store.conn.execute(
            text("""SELECT p.task_id,p.candidate_id,p.month,p.version,h.revision
            FROM production_plan p JOIN planning_task t ON t.id=p.task_id AND p.workspace_id=t.workspace_id
            LEFT JOIN planning_history h ON h.task_id=t.id AND h.action='confirm'
            WHERE p.id=:plan_id AND t.user_id=:user AND t.workspace_id=:space"""),
            params,
        ).first()
        if not plan:
            raise HTTPException(404, "正式计划不存在")
        if not plan.revision:
            raise InvalidPlan("缺少正式计划的确认记录")
        task_id, revision, candidate_id = plan.task_id, plan.revision, plan.candidate_id
        plan_version = plan.version
        plan_month = plan.month.isoformat()[:7]
    else:
        task_id, revision, candidate_id = ref.task_id, ref.revision, ref.candidate_id
    saved = store.conn.scalar(
        text("""SELECT h.snapshot FROM planning_history h
        JOIN planning_task t ON t.id=h.task_id
        WHERE h.task_id=:task AND h.revision=:rev AND t.user_id=:user AND t.workspace_id=:space"""),
        {**params, "task": task_id, "rev": revision},
    )
    if not saved:
        raise HTTPException(404, "找不到该任务历史版本")
    task = Task.model_validate_json(encode(saved["task"]))
    state = task.state
    if task.id != task_id or task.revision != revision or not state.month or not state.input_id:
        raise InvalidPlan("历史版本与输入引用不匹配")
    if candidate_id not in state.candidate_ids:
        raise InvalidPlan("所选候选不属于指定的任务版本")
    if isinstance(ref, PlanRef) and (
        state.plan_id != ref.plan_id
        or state.selected_candidate_id != candidate_id
        or state.simulation
        or plan_month != state.month
    ):
        raise InvalidPlan("正式计划与确认快照不一致")
    record = store.conn.execute(
        text("""SELECT i.version,i.snapshot,c.details
        FROM planning_candidate c JOIN planning_input i ON i.id=c.input_id AND i.workspace_id=:space
        WHERE c.task_id=:task AND c.id=:candidate AND c.input_id=:input AND c.generation=:generation
        AND i.month=cast(:month as date)"""),
        {
            **params,
            "task": task_id,
            "candidate": candidate_id,
            "input": state.input_id,
            "generation": state.generation,
            "month": state.month + "-01",
        },
    ).first()
    if not record or not record.details:
        raise InvalidPlan("候选明细或原始输入快照缺失")
    if (state.simulation and not state.input_id.startswith("trial-")) or (
        not state.simulation and state.input_id != f"{state.month}-v{record.version}"
    ):
        raise InvalidPlan("输入编号和快照版本不一致")
    labels = saved["labels"][candidate_id]
    if not isinstance(labels, list) or not labels or not set(labels) <= set(state.strategies):
        raise InvalidPlan("候选策略标签无效")
    data = freeze(state.month, record.version, record.snapshot)
    rows = ALLOCATIONS.validate_json(encode(record.details), strict=True)
    stats = calculate(data, rows)
    if not stats.summary.produced:
        raise InvalidPlan("候选排产量为空")
    source = Source(
        kind="FORMAL" if isinstance(ref, PlanRef) else "TRIAL",
        task_id=task_id,
        revision=revision,
        generation=state.generation,
        candidate_id=candidate_id,
        strategies=tuple(labels),
        month=state.month,
        input_id=state.input_id,
        input_version=record.version,
        simulation=state.simulation,
        plan_id=ref.plan_id if isinstance(ref, PlanRef) else None,
        plan_version=plan_version,
        snapshot_at=task.updated_at,
    )
    return Section(source, stats, rows)


def build(store: Store, request: PreviewRequest) -> ReportData:
    try:
        target = read_section(store, request.target)
        baseline = read_section(store, request.baseline) if request.baseline else None
    except InvalidPlan:
        raise
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise InvalidPlan("报告来源损坏，请检查历史快照和排程明细") from exc
    return ReportData(
        kind="COMPARISON" if baseline else target.source.kind,
        generated_at=datetime.now(UTC),
        target=target,
        baseline=baseline,
        delta=compare(baseline.indicators, target.indicators) if baseline else None,
    )


def choices(store: Store) -> list[Doc]:
    rows = store.conn.execute(
        text("""SELECT h.task_id,h.revision,t.revision AS head,t.status,t.stage,p.version,p.current_plan,h.action,h.created_at,
            h.snapshot->'task'->'state' AS state,h.snapshot->'labels' AS labels
        FROM planning_history h JOIN planning_task t ON t.id=h.task_id
        LEFT JOIN production_plan p ON p.task_id=t.id
            WHERE t.user_id=:user AND t.workspace_id=:space
        AND h.action IN ('generation_ready','confirm')
        ORDER BY h.created_at DESC,h.task_id,h.revision DESC"""),
        {"user": store.user, "space": store.space},
    )
    result: list[Doc] = []
    for row in rows:
        state = row.state
        formal = row.action == "confirm"
        ids = [state["selected_candidate_id"]] if formal else state["candidate_ids"]
        for cid in ids:
            ref = (
                {"plan_id": state["plan_id"]}
                if formal
                else {"task_id": row.task_id, "revision": row.revision, "candidate_id": cid}
            )
            result.append(
                {
                    "ref": ref,
                    "key": state["plan_id"] if formal else f"{row.task_id}:{row.revision}:{cid}",
                    "version": row.version if formal else None,
                    "current": bool(row.current_plan and formal),
                    "head": row.head,
                    "main": bool(
                        formal
                        and row.current_plan
                        and row.stage == "plan_confirmed"
                        and row.status == "waiting"
                    ),
                    "month": state["month"],
                    "input_id": state["input_id"],
                    "simulation": state["simulation"],
                    "task_id": row.task_id,
                    "revision": row.revision,
                    "generation": state["generation"],
                    "candidate_id": cid,
                    "position": state["candidate_ids"].index(cid),
                    "created_at": row.created_at,
                    "strategies": row.labels.get(cid, []),
                }
            )
    return result


def display_choices(store: Store) -> list[Doc]:
    """Batch load historical totals only for the UI, not for chat resolution."""
    options = choices(store)
    if not options:
        return []
    rows = store.conn.execute(
        text("""SELECT c.task_id,c.id,c.input_id,c.generation,c.details,i.version,
            i.month,i.snapshot
        FROM planning_candidate c JOIN planning_task t ON t.id=c.task_id
        JOIN planning_input i ON i.workspace_id=t.workspace_id AND i.id=c.input_id
        WHERE t.user_id=:user AND t.workspace_id=:space AND c.id=ANY(:ids)"""),
        {
            "user": store.user,
            "space": store.space,
            "ids": list({o["candidate_id"] for o in options}),
        },
    )
    summaries = {}
    for row in rows:
        month = row.month.isoformat()[:7]
        try:
            data = freeze(month, row.version, row.snapshot)
            metrics = validate(data, ALLOCATIONS.validate_json(encode(row.details), strict=True))
        except (ValueError, TypeError, AttributeError, KeyError):
            # A damaged archive should not hide unrelated choices.
            continue
        if not metrics.produced:
            continue
        summaries[row.task_id, row.id, row.input_id, row.generation, month] = {
            "demand": data.demand,
            "produced": metrics.produced,
            "shortage": metrics.shortage,
            "gaps": {k: v for k, v in metrics.gaps.items() if v},
            "daily_capacity": {line.code: line.daily_capacity for line in data.lines},
            "working_days": len(data.days),
        }
    for option in options:
        option["overview"] = summaries.get(
            (
                option["task_id"],
                option["candidate_id"],
                option["input_id"],
                option["generation"],
                option["month"],
            )
        )
    return options
