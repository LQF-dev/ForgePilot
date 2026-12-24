"""Only serializable business facts belong in a task snapshot."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.scheduling.strategies import STRATEGIES


class Stage(StrEnum):
    INPUT_SELECTION = "input_selection"
    PLAN_COMPARISON = "plan_comparison"
    PLAN_CONFIRMED = "plan_confirmed"
    REPORT_EXPORTED = "report_exported"


class Status(StrEnum):
    WAITING = "waiting"
    RUNNING = "running"
    FAILED = "failed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


OPEN = frozenset((Status.WAITING, Status.RUNNING, Status.FAILED))
LEGAL = {
    Stage.INPUT_SELECTION: OPEN | {Status.CANCELLED, Status.EXPIRED},
    Stage.PLAN_COMPARISON: OPEN | {Status.CANCELLED, Status.EXPIRED},
    Stage.PLAN_CONFIRMED: OPEN | {Status.COMPLETED},
    Stage.REPORT_EXPORTED: frozenset({Status.COMPLETED}),
}
Id = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^\S+$")]
Month = Annotated[str, Field(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")]


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Operation(Frozen):
    kind: Literal["generate", "regenerate", "retry_strategy", "export"]
    operation_id: Id
    generation: int = Field(gt=0)
    attempt: int = Field(default=1, gt=0)
    strategy: Id | None = None


class Failure(Frozen):
    operation: Operation
    code: Id
    retryable: bool


class State(Frozen):
    schema_version: Literal[1] = 1
    month: Month | None = None
    input_id: Id | None = None
    simulation: bool = False
    strategies: tuple[str, ...] = tuple(STRATEGIES)
    generation: int = Field(default=0, ge=0)
    candidate_ids: tuple[Id, ...] = ()
    failed_strategies: tuple[str, ...] = ()
    selected_candidate_id: Id | None = None
    expected_plan_id: Id | None = None
    plan_id: Id | None = None
    report_id: Id | None = None
    pending: Operation | None = None
    last_error: Failure | None = None

    @model_validator(mode="after")
    def references(self) -> Self:
        for group in (self.strategies, self.failed_strategies, self.candidate_ids):
            if len(group) != len(set(group)):
                raise ValueError("重复策略或候选")
        if not self.strategies or not set(self.strategies) <= STRATEGIES.keys():
            raise ValueError("策略未注册或为空")
        if not set(self.failed_strategies) <= set(self.strategies):
            raise ValueError("失败策略不属于本轮")
        if self.input_id and not self.month or self.simulation and not self.input_id:
            raise ValueError("输入引用缺少月份或试算快照")
        if self.selected_candidate_id and self.selected_candidate_id not in self.candidate_ids:
            raise ValueError("选中的候选不在本轮")
        if self.expected_plan_id and not self.selected_candidate_id:
            raise ValueError("尚未选择候选")
        return self


class Task(Frozen):
    id: Id
    stage: Stage
    status: Status
    state: State
    revision: int = Field(gt=0)
    updated_at: AwareDatetime
    parent_id: Id | None = None

    @model_validator(mode="after")
    def check(self) -> Self:
        s = self.state
        if self.status not in LEGAL[self.stage]:
            raise ValueError("阶段与运行状态不兼容")
        if (self.status == Status.RUNNING) != (s.pending is not None) or (
            self.status == Status.FAILED
        ) != (s.last_error is not None):
            raise ValueError("pending 或 last_error 与运行状态不符")
        if self.stage == Stage.INPUT_SELECTION:
            if s.candidate_ids or s.failed_strategies:
                raise ValueError("输入阶段不能有活动候选")
        elif (
            not s.input_id
            or not s.generation
            or not s.candidate_ids
            or len(s.failed_strategies) + len(s.candidate_ids) > len(s.strategies)
        ):
            raise ValueError("缺少有效输入、轮次或候选")
        formal = self.stage in (Stage.PLAN_CONFIRMED, Stage.REPORT_EXPORTED)
        if formal != bool(s.plan_id) or (formal and (s.simulation or not s.selected_candidate_id)):
            raise ValueError("正式计划必须绑定已选择的非试算候选")
        if bool(s.report_id) != (self.stage == Stage.REPORT_EXPORTED):
            raise ValueError("报告引用与阶段不符")
        op = s.pending or (s.last_error.operation if s.last_error else None)
        if op:
            kinds = {
                Stage.INPUT_SELECTION: {"generate"},
                Stage.PLAN_COMPARISON: {"regenerate", "retry_strategy"},
                Stage.PLAN_CONFIRMED: {"export"},
            }
            if not s.input_id or op.kind not in kinds.get(self.stage, set()):
                raise ValueError("操作与阶段不符")
            if op.generation != s.generation + int(op.kind in ("generate", "regenerate")):
                raise ValueError("目标轮次错误")
            if (op.kind == "retry_strategy" and op.strategy not in s.failed_strategies) or (
                op.kind != "retry_strategy" and op.strategy
            ):
                raise ValueError("重试对象错误")
        return self
