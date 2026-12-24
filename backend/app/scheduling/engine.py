"""Run registered strategies on the same immutable snapshot, verify and group results."""

from dataclasses import dataclass, field

from .inputs import InputError, Inputs
from .strategies import STRATEGIES, Rows
from .validation import InvalidPlan, Metrics, validate

ALGORITHM_VERSION = "1.0"


@dataclass
class Candidate:
    strategies: list[str]
    rows: Rows
    metrics: Metrics


@dataclass
class Preview:
    month: str
    input_version: int
    algorithm_version: str
    demand: int
    capacity: int
    working_days: int
    candidates: list[Candidate] = field(default_factory=list)
    rejected: dict[str, str] = field(default_factory=dict)
    message: str = ""
    empty_metrics: Metrics | None = None


def schedule(
    data: Inputs,
    strategies: tuple[str, ...] = tuple(STRATEGIES),
    *,
    algorithm_version: str = ALGORITHM_VERSION,
) -> Preview:
    if algorithm_version != ALGORITHM_VERSION:
        raise InputError("不支持的算法版本")
    if (
        not strategies
        or len(set(strategies)) != len(strategies)
        or set(strategies) - STRATEGIES.keys()
    ):
        raise InputError("请选择至少一个已注册策略，不能重复")
    result = Preview(
        data.month, data.version, algorithm_version, data.demand, data.capacity, len(data.days)
    )
    if not data.demand:
        result.message = "总需求为零，无需排程"
    elif not data.days:
        result.message = "本月没有开工日，请调整工作日历"
    elif not any(p.quantity and p.lines for p in data.products):
        result.message = "有需求的产品均无可用产能，请检查产线支持产品和日产能"
    if result.message:
        result.empty_metrics = validate(data, ())
        return result

    grouped: dict[Rows, Candidate] = {}
    for name in strategies:
        try:
            rows = STRATEGIES[name](data)
            metrics = validate(data, rows)
            rows = tuple(sorted(rows))
            if not metrics.produced:
                raise InvalidPlan("存在可用产能，但没有生成有效产量")
        except InvalidPlan as exc:
            result.rejected[name] = str(exc)
            continue
        if rows not in grouped:
            grouped[rows] = Candidate([], rows, metrics)
        grouped[rows].strategies.append(name)
    result.candidates = list(grouped.values())
    if not result.candidates:
        result.message = "所有策略均未通过结果校验"
    return result
