"""One contract shared by previews, later summaries and file renderers."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.scheduling.validation import Allocation

Id = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class RequestModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class CandidateRef(RequestModel):
    task_id: Id
    revision: int = Field(gt=0, le=9223372036854775807)
    candidate_id: Id


class PlanRef(RequestModel):
    plan_id: Id


type Reference = CandidateRef | PlanRef


class PreviewRequest(RequestModel):
    target: Reference
    baseline: Reference | None = None


@dataclass(frozen=True)
class Source:
    kind: Literal["TRIAL", "FORMAL"]
    task_id: str
    revision: int
    generation: int
    candidate_id: str
    strategies: tuple[str, ...]
    month: str
    input_id: str
    input_version: int
    simulation: bool
    plan_id: str | None
    plan_version: int | None
    snapshot_at: datetime


@dataclass(frozen=True)
class Summary:
    working_days: int
    demand: int
    capacity: int
    produced: int
    shortage: int
    remaining: int
    fulfillment_pct: float | None
    utilization_pct: float | None
    spread: int


@dataclass(frozen=True)
class Delivery:
    priority: str
    demand: int
    produced: int
    shortage: int
    fulfillment_pct: float | None
    reason: str | None


@dataclass(frozen=True)
class Load:
    capacity: int
    produced: int
    remaining: int
    utilization_pct: float | None


@dataclass(frozen=True)
class LineLoad(Load):
    daily_capacity: int
    supported_products: tuple[str, ...]


@dataclass(frozen=True)
class Indicators:
    summary: Summary
    products: dict[str, Delivery]
    lines: dict[str, LineLoad]
    days: dict[date, Load]


@dataclass(frozen=True)
class Section:
    source: Source
    indicators: Indicators
    rows: tuple[Allocation, ...]


@dataclass(frozen=True)
class SummaryDelta:
    working_days: int
    demand: int
    capacity: int
    produced: int
    shortage: int
    remaining: int
    fulfillment_pp: float | None
    utilization_pp: float | None
    spread: int


type Presence = Literal["added", "removed", "both"]


@dataclass(frozen=True)
class ProductDelta:
    presence: Presence
    demand: int
    produced: int
    shortage: int
    fulfillment_pp: float | None
    priority_changed: bool


@dataclass(frozen=True)
class LoadDelta:
    presence: Presence
    capacity: int
    produced: int
    remaining: int
    utilization_pp: float | None


@dataclass(frozen=True)
class LineDelta(LoadDelta):
    daily_capacity: int
    support_changed: bool


@dataclass(frozen=True)
class Differences:
    summary: SummaryDelta
    products: dict[str, ProductDelta]
    lines: dict[str, LineDelta]
    days: dict[date, LoadDelta]


@dataclass(frozen=True)
class ReportData:
    kind: Literal["TRIAL", "FORMAL", "COMPARISON"]
    generated_at: datetime
    target: Section
    baseline: Section | None
    delta: Differences | None
    metric_version: str = "1.0"
    quantity_unit: str = "件"
