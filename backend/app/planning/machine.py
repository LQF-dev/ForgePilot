"""Single-process teaching implementation. No database, workers or HTTP commands."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field

from app.scheduling.engine import Candidate, Preview, schedule
from app.scheduling.inputs import Inputs
from app.scheduling.strategies import Rows
from app.scheduling.validation import InvalidPlan, validate

from .models import OPEN, Failure, Frozen, Id, Month, Operation, Stage, State, Status, Task


class Rejected(ValueError):
    """Business rule violation; no snapshot committed."""


class Command(Frozen):
    task_id: Id
    expected_revision: int = Field(gt=0)
    action: Literal[
        "update_input",
        "generate",
        "select",
        "regenerate",
        "retry_strategy",
        "adjust_input",
        "confirm",
        "retry",
        "dismiss_error",
        "export",
        "finish",
        "cancel",
    ]
    input_id: Id | None = None
    month: Month | None = None
    strategies: tuple[str, ...] | None = None
    strategy: Id | None = None
    candidate_id: Id | None = None
    confirmed: bool = False
    accept_gap: bool = False
    accept_replacement: bool = False


FIELDS = {
    "update_input": {"month", "input_id", "strategies"},
    "adjust_input": {"month", "input_id", "strategies"},
    "generate": {"confirmed"},
    "regenerate": {"confirmed"},
    "retry_strategy": {"strategy"},
    "select": {"candidate_id"},
    "confirm": {"candidate_id", "confirmed", "accept_gap", "accept_replacement"},
}


def uid() -> str:
    return uuid4().hex


class Machine:
    """One trusted workspace. The caller supplies validated inputs and owns this instance."""

    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.clock = clock
        self._lock = RLock()
        self._tasks: dict[str, Task] = {}
        self._inputs: dict[str, Inputs] = {}
        self._current: dict[str, str] = {}
        self._rows: dict[tuple[str, str], Rows] = {}
        self._labels: dict[tuple[str, str], tuple[str, ...]] = {}
        self._plans: dict[str, str] = {}

    def bind(self, data: Inputs, *, simulation: bool = False) -> str:
        """Register a trusted snapshot. Simulation never changes the effective pointer."""
        with self._lock:
            ref = "trial-" + uid() if simulation else f"{data.month}-v{data.version}"
            if ref in self._inputs and self._inputs[ref] != data:
                raise Rejected("同一版本不能覆盖")
            if not simulation:
                current = self._current.get(data.month)
                if current and self._inputs[current].version > data.version:
                    raise Rejected("不能回退生效版本")
                self._current[data.month] = ref
            self._inputs[ref] = data
            return ref

    def _input(self, ref: str | None) -> Inputs:
        if not ref or ref not in self._inputs:
            raise Rejected("请绑定有效输入快照")
        return self._inputs[ref]

    def start(
        self,
        *,
        month: str | None = None,
        input_id: str | None = None,
        strategies: tuple[str, ...] = State().strategies,
    ) -> Task:
        with self._lock:
            return self._create(month, input_id, strategies, None)

    def _create(
        self, month: str | None, ref: str | None, strategies: tuple[str, ...], parent: str | None
    ) -> Task:
        if ref is not None:
            data = self._input(ref)
            if month is not None and data.month != month:
                raise Rejected("输入月份不符")
            month = data.month
        state = State(
            month=month,
            input_id=ref,
            simulation=bool(ref and ref.startswith("trial-")),
            strategies=strategies,
        )
        task = Task(
            id=uid(),
            stage=Stage.INPUT_SELECTION,
            status=Status.WAITING,
            revision=1,
            state=state,
            updated_at=self.clock(),
            parent_id=parent,
        )
        self._tasks[task.id] = task
        return task

    def fork(self, task_id: str) -> Task:
        with self._lock:
            s = self.restore(task_id).state
            return self._create(
                s.month, None if s.simulation else s.input_id, s.strategies, task_id
            )

    def restore(self, task_id: str) -> Task:
        with self._lock:
            if task_id not in self._tasks:
                raise Rejected("任务不存在")
            return self._tasks[task_id]

    def candidate(self, task_id: str, candidate_id: str) -> Candidate:
        with self._lock:
            s = self.restore(task_id).state
            key = (task_id, candidate_id)
            if candidate_id not in s.candidate_ids or key not in self._rows:
                raise Rejected("候选不属于当前轮次")
            rows = self._rows[key]
            return Candidate(list(self._labels[key]), rows, validate(self._input(s.input_id), rows))

    def _save(self, t: Task, stage: Stage, status: Status, **changes: Any) -> Task:
        # model_copy(update=...) skips validation. Reconstruct both layers before committing.
        state = State.model_validate({**t.state.model_dump(), **changes})
        new = Task(
            id=t.id,
            parent_id=t.parent_id,
            stage=stage,
            status=status,
            state=state,
            revision=t.revision + 1,
            updated_at=self.clock(),
        )
        self._tasks[t.id] = new
        return new

    def _read(self, task_id: str, revision: int) -> Task:
        task = self.restore(task_id)
        if type(revision) is not int or task.revision != revision:
            raise Rejected("任务版本已变化，请重新读取")
        return task

    def _usable(self, s: State) -> bool:
        if not s.input_id or not s.month or s.input_id not in self._inputs:
            return False
        data = self._inputs[s.input_id]
        return (s.simulation or self._current.get(s.month) == s.input_id) and bool(
            data.days and any(p.lines and p.quantity for p in data.products)
        )

    def allowed_actions(self, task_id: str) -> frozenset[str]:
        with self._lock:
            t = self.restore(task_id)
            s = t.state
            if t.status not in OPEN:
                return frozenset()
            actions = set() if t.stage == Stage.PLAN_CONFIRMED else {"cancel"}
            if t.status == Status.FAILED:
                if t.stage == Stage.PLAN_CONFIRMED:
                    return frozenset(
                        {"retry"} if s.last_error and s.last_error.retryable else set()
                    )
                actions.add("dismiss_error")
                if s.last_error and s.last_error.retryable and self._usable(s):
                    actions.add("retry")
            elif t.status == Status.WAITING:
                if t.stage == Stage.INPUT_SELECTION:
                    actions.add("update_input")
                    if self._usable(s):
                        actions.add("generate")
                elif t.stage == Stage.PLAN_COMPARISON:
                    actions.add("adjust_input")
                    if self._usable(s):
                        actions.add("regenerate")
                        if s.failed_strategies:
                            actions.add("retry_strategy")
                        if all((t.id, c) in self._rows for c in s.candidate_ids):
                            actions.add("select")
                            if (
                                s.selected_candidate_id
                                and not s.simulation
                                and self._plans.get(s.month or "") == s.expected_plan_id
                            ):
                                actions.add("confirm")
                else:
                    actions.update(("export", "finish"))
            return frozenset(actions)

    def resume(self, cmd: Command) -> Task:
        with self._lock:
            cmd = Command.model_validate(cmd.model_dump(exclude_unset=True))
            t = self._read(cmd.task_id, cmd.expected_revision)
            s = t.state
            a = cmd.action
            if a not in self.allowed_actions(t.id):
                if t.status not in OPEN:
                    raise Rejected("任务已结束，只能读取或另开任务")
                if t.status == Status.RUNNING:
                    raise Rejected("正在执行，请等待当前操作完成")
                if (
                    a == "confirm"
                    and t.stage == Stage.PLAN_COMPARISON
                    and t.status == Status.WAITING
                ):
                    if s.simulation:
                        raise Rejected("试算不能确认，请保存生效输入并重新排程")
                    if not self._usable(s):
                        raise Rejected("输入已变化，请调整输入并重新排程")
                    if not s.selected_candidate_id:
                        raise Rejected("请先选择本轮候选")
                    if self._plans.get(s.month or "") != s.expected_plan_id:
                        raise Rejected("正式计划已变化，请重新选择并核对差异")
                    raise Rejected("候选引用缺失，请重新生成")
                if (
                    a == "generate"
                    and t.stage == Stage.INPUT_SELECTION
                    and t.status == Status.WAITING
                ):
                    data = self._input(s.input_id)
                    if not data.demand:
                        raise Rejected("总需求为零，无需排程")
                    if not data.days:
                        raise Rejected("没有开工日，请调整日历")
                    raise Rejected("输入版本已变化或没有可用产能")
                raise Rejected(
                    f"{t.stage.value}/{t.status.value} 当前不允许 {a}，请检查输入版本、选择和正式计划"
                )
            if (
                cmd.model_fields_set
                - {"task_id", "expected_revision", "action"}
                - FIELDS.get(a, set())
            ):
                raise Rejected("动作包含无关参数")
            if a == "cancel":
                return self._save(t, t.stage, Status.CANCELLED, pending=None, last_error=None)
            if a == "finish":
                return self._save(t, t.stage, Status.COMPLETED)
            if a == "dismiss_error":
                return self._save(t, t.stage, Status.WAITING, last_error=None)
            if a in ("update_input", "adjust_input"):
                return self._change_input(t, cmd)
            if a == "select":
                if cmd.candidate_id not in s.candidate_ids:
                    raise Rejected("候选不属于本轮")
                return self._save(
                    t,
                    t.stage,
                    Status.WAITING,
                    selected_candidate_id=cmd.candidate_id,
                    expected_plan_id=self._plans.get(s.month or ""),
                )
            if a == "confirm":
                return self._confirm(t, cmd)
            return self._launch(t, cmd)

    def _change_input(self, t: Task, cmd: Command) -> Task:
        s = t.state
        ref = cmd.input_id
        if cmd.action == "adjust_input" and not ref:
            raise Rejected("请明确选择调整后的输入")
        if ref is None and cmd.month in (None, s.month):
            ref = s.input_id
        month = cmd.month or s.month
        if ref:
            data = self._input(ref)
            if cmd.month and cmd.month != data.month:
                raise Rejected("月份与输入快照不符")
            month = data.month
        return self._save(
            t,
            Stage.INPUT_SELECTION,
            Status.WAITING,
            month=month,
            input_id=ref,
            strategies=s.strategies if cmd.strategies is None else cmd.strategies,
            simulation=bool(ref and ref.startswith("trial-")),
            candidate_ids=(),
            failed_strategies=(),
            selected_candidate_id=None,
            expected_plan_id=None,
        )

    def _launch(self, t: Task, cmd: Command) -> Task:
        s = t.state
        if cmd.action == "retry" and s.last_error:
            old = s.last_error.operation
            op = old.model_copy(update={"operation_id": uid(), "attempt": old.attempt + 1})
        elif cmd.action == "export":
            op = Operation(kind="export", operation_id=uid(), generation=s.generation)
        elif cmd.action == "retry_strategy":
            if cmd.strategy not in s.failed_strategies:
                raise Rejected("只能补算本轮失败策略")
            op = Operation(
                kind="retry_strategy",
                attempt=2,
                operation_id=uid(),
                generation=s.generation,
                strategy=cmd.strategy,
            )
        elif cmd.action in ("generate", "regenerate") and cmd.confirmed:
            op = Operation(kind=cmd.action, operation_id=uid(), generation=s.generation + 1)
        else:
            raise Rejected("生成前请明确确认输入")
        return self._save(t, t.stage, Status.RUNNING, pending=op, last_error=None)

    def _confirm(self, t: Task, cmd: Command) -> Task:
        s = t.state
        if not cmd.confirmed or not cmd.candidate_id or cmd.candidate_id != s.selected_candidate_id:
            raise Rejected("请明确确认已选候选")
        data = self._input(s.input_id)
        metrics = validate(data, self._rows[t.id, cmd.candidate_id])
        if metrics.shortage and not cmd.accept_gap:
            raise Rejected(f"请明确接受 {metrics.shortage} 件缺口")
        if s.expected_plan_id and not cmd.accept_replacement:
            raise Rejected("请明确接受替换已有计划")
        plan = uid()
        saved = self._save(t, Stage.PLAN_CONFIRMED, Status.WAITING, plan_id=plan)
        self._plans[data.month] = plan
        return saved

    def _operation(self, task_id: str, revision: int, operation_id: str) -> tuple[Task, Operation]:
        task = self._read(task_id, revision)
        op = task.state.pending
        if not op or op.operation_id != operation_id:
            raise Rejected("作业已结束或操作编号不符")
        return task, op

    def operation_failed(
        self, task_id: str, revision: int, operation_id: str, code: str, *, retryable: bool = True
    ) -> Task:
        with self._lock:
            t, op = self._operation(task_id, revision, operation_id)
            error = Failure(operation=op, code=code, retryable=retryable)
            return self._save(t, t.stage, Status.FAILED, pending=None, last_error=error)

    def report_ready(self, task_id: str, revision: int, operation_id: str, report_id: str) -> Task:
        with self._lock:
            task, op = self._operation(task_id, revision, operation_id)
            if op.kind != "export":
                raise Rejected("当前操作不是报告生成")
            return self._save(
                task, Stage.REPORT_EXPORTED, Status.COMPLETED, pending=None, report_id=report_id
            )

    def run(self, task_id: str, revision: int, operation_id: str) -> Task:
        """Trusted local executor. Never accept candidate details from a user command."""
        with self._lock:
            t, op = self._operation(task_id, revision, operation_id)
            if op.kind == "export":
                raise Rejected("报告由报告 Worker 执行")
            s = t.state
            data = self._input(s.input_id)
        try:
            result = schedule(data, (op.strategy,) if op.strategy else s.strategies)
            for candidate in result.candidates:
                validate(data, candidate.rows)
        except InvalidPlan:
            return self.operation_failed(task_id, revision, operation_id, "INVALID_RESULT")
        except Exception:
            # Do not strand a task in running if an algorithm raises unexpectedly.
            self.operation_failed(task_id, revision, operation_id, "ENGINE_ERROR")
            raise
        return self.merge(task_id, revision, operation_id, result)

    def merge(self, task_id: str, revision: int, operation_id: str, result: Preview) -> Task:
        """Apply one fully collected operation through the same state transition."""
        with self._lock:
            t, op = self._operation(task_id, revision, operation_id)
            s = t.state
            if op.kind == "export":
                raise Rejected("报告不能归并为候选")
            if not result.candidates:
                return self.operation_failed(task_id, revision, operation_id, "NO_VALID_PLAN")
            ids = list(s.candidate_ids) if op.strategy else []
            failures = list(s.failed_strategies) if op.strategy else list(result.rejected)
            if op.strategy:
                failures.remove(op.strategy)
            extra: dict[tuple[str, str], Rows] = {}
            labels: dict[tuple[str, str], tuple[str, ...]] = {}
            for candidate in result.candidates:
                match = next(
                    (c for c in ids if self._rows.get((task_id, c)) == candidate.rows), None
                )
                if match:
                    key = (task_id, match)
                    labels[key] = self._labels[key] + tuple(candidate.strategies)
                    continue
                cid = uid()
                ids.append(cid)
                extra[task_id, cid] = candidate.rows
                labels[task_id, cid] = tuple(candidate.strategies)
            saved = self._save(
                t,
                Stage.PLAN_COMPARISON,
                Status.WAITING,
                pending=None,
                generation=op.generation,
                candidate_ids=tuple(ids),
                failed_strategies=tuple(failures),
                selected_candidate_id=None,
                expected_plan_id=None,
            )
            self._rows.update(extra)
            self._labels.update(labels)
            return saved

    def expire(self, task_id: str, revision: int, deadline: datetime) -> Task:
        with self._lock:
            t = self._read(task_id, revision)
            if (
                t.stage not in (Stage.INPUT_SELECTION, Stage.PLAN_COMPARISON)
                or t.status not in (Status.WAITING, Status.FAILED)
                or deadline != t.updated_at + timedelta(days=7)
                or self.clock() < deadline
            ):
                raise Rejected("未达到过期条件")
            return self._save(t, t.stage, Status.EXPIRED, last_error=None)
