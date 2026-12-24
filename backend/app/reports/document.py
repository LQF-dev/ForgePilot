"""One ordered set of typed tables for both file formats."""

from dataclasses import dataclass
from datetime import date

from .analysis import AnalyzedReport
from .models import Section

type Cell = str | int | float | date | None
type Row = tuple[Cell, ...]


@dataclass(frozen=True)
class Table:
    title: str
    headers: tuple[str, ...]
    widths: tuple[int, ...]
    rows: list[Row]


@dataclass(frozen=True)
class Document:
    title: str
    subtitle: str
    tables: list[Table]


NAMES = {"priority_first": "优先级优先", "demand_first": "需求优先", "balanced": "均衡生产"}
PRESENCE = {"added": "新增", "removed": "移除", "both": "两版均有"}
PRIORITY = {"high": "高", "medium": "中", "low": "低"}


def label(section: Section) -> str:
    s = section.source
    if s.kind == "FORMAL":
        return f"正式计划 v{s.plan_version}"
    return "私有试算" if s.simulation else "候选试算"


def assemble(result: AnalyzedReport) -> Document:
    r, a = result.report, result.analysis
    tables: list[Table] = []

    def add(title: str, headers: str, widths: tuple[int, ...], rows: list[Row]) -> None:
        tables.append(Table(title, tuple(headers.split()), widths, rows))

    target = r.target
    base = r.baseline
    parts = [("目标", target)]
    if base:
        parts.append(("基准", base))
    mode = {"ai": "AI 分析", "rules": "本地规则", "fallback": "降级为本地规则"}[a.mode]
    subtitle = f"{mode} {a.model or a.fallback_reason or ''}   /   数量单位  件   /   {r.generated_at.isoformat(timespec='seconds')}"
    summary = target.indicators.summary
    before = base.indicators.summary if base else None
    diff = r.delta
    overall: list[Row] = []
    for name, key, dk, unit in (
        ("需求", "demand", "demand", "件"),
        ("排产", "produced", "produced", "件"),
        ("缺口", "shortage", "shortage", "件"),
        ("满足率", "fulfillment_pct", "fulfillment_pp", "%"),
        ("产能", "capacity", "capacity", "件"),
        ("利用率", "utilization_pct", "utilization_pp", "%"),
        ("余量", "remaining", "remaining", "件"),
        ("开工天数", "working_days", "working_days", "天"),
        ("日产极差", "spread", "spread", "件"),
    ):
        row: Row = (name, unit, getattr(summary, key))
        if before and diff:
            row += (
                getattr(before, key),
                getattr(diff.summary, dk),
                "百分点" if unit == "%" else unit,
            )
        overall.append(row)
    if diff:
        add(
            "总体指标", "指标 单位 目标 基准 目标减基准 差值单位", (23, 12, 16, 16, 20, 14), overall
        )
    else:
        add("总体指标", "指标 单位 目标", (25, 15, 25), overall)

    notes: list[Row] = []
    for kind, items in (
        ("概览", (a.summary,)),
        ("重点", a.findings),
        ("对比", (a.comparison,)),
        ("建议", a.recommendations),
    ):
        for item in items:
            if item:
                notes.append((kind, item.text, ", ".join(item.references)))
    add("分析摘要", "类别 内容 证据编号", (10, 65, 31), notes)
    if diff:
        add(
            "产品差异",
            "产品 状态 需求差 排产差 缺口差 满足率差(百分点) 优先级变化",
            (16, 14, 12, 12, 12, 22, 14),
            [
                (
                    k,
                    PRESENCE[p.presence],
                    p.demand,
                    p.produced,
                    p.shortage,
                    p.fulfillment_pp,
                    "是" if p.priority_changed else "否",
                )
                for k, p in diff.products.items()
            ],
        )
        add(
            "产线差异",
            "产线 状态 日产能差 产能差 排产差 余量差 利用率差(百分点) 适配变化",
            (14, 13, 12, 11, 11, 11, 21, 12),
            [
                (
                    k,
                    PRESENCE[l.presence],
                    l.daily_capacity,
                    l.capacity,
                    l.produced,
                    l.remaining,
                    l.utilization_pp,
                    "是" if l.support_changed else "否",
                )
                for k, l in diff.lines.items()
            ],
        )
        add(
            "逐日差异",
            "日期 状态 产能差 排产差 余量差 利用率差(百分点)",
            (19, 14, 13, 13, 13, 23),
            [
                (day, PRESENCE[d.presence], d.capacity, d.produced, d.remaining, d.utilization_pp)
                for day, d in diff.days.items()
            ],
        )
    sources: list[Row] = []
    for role, part in parts:
        s = part.source
        stats = part.indicators
        for key, val in (
            ("来源", label(part)),
            ("月份", s.month),
            ("输入版本", s.input_version),
            ("策略", " / ".join(NAMES.get(x, x) for x in s.strategies)),
            ("输入", s.input_id),
            ("任务", s.task_id),
            ("历史版本", s.revision),
            ("生成轮次", s.generation),
            ("候选", s.candidate_id),
            ("正式计划", s.plan_id or "无"),
            ("快照时间", s.snapshot_at.isoformat()),
        ):
            sources.append((role, key, val))
        add(
            role + "产品",
            "产品 优先级 需求 排产 缺口 满足率% 缺口说明",
            (13, 10, 10, 10, 10, 12, 37),
            [
                (
                    code,
                    PRIORITY.get(p.priority, p.priority),
                    p.demand,
                    p.produced,
                    p.shortage,
                    p.fulfillment_pct,
                    p.reason or "无",
                )
                for code, p in stats.products.items()
            ],
        )
        add(
            role + "产线",
            "产线 日产能 产能 排产 余量 利用率% 支持产品",
            (15, 12, 12, 12, 12, 13, 27),
            [
                (
                    code,
                    l.daily_capacity,
                    l.capacity,
                    l.produced,
                    l.remaining,
                    l.utilization_pct,
                    "、".join(l.supported_products),
                )
                for code, l in stats.lines.items()
            ],
        )
        add(
            role + "逐日",
            "日期 产能 排产 余量 利用率%",
            (22, 16, 16, 16, 16),
            [
                (day, d.capacity, d.produced, d.remaining, d.utilization_pct)
                for day, d in stats.days.items()
            ],
        )
        add(
            role + "排程",
            "日期 产线 产品 排产量",
            (24, 20, 20, 18),
            [(x.day, x.line, x.product, x.quantity) for x in part.rows],
        )
    add(
        "证据索引",
        "编号 数值或说明 单位 报告字段",
        (24, 29, 11, 43),
        [(k, v.value, v.unit, v.path) for k, v in a.evidence.items()],
    )
    sources.extend(
        [("报告", "指标版本", r.metric_version), ("报告", "提示词版本", a.prompt_version)]
    )
    add("版本来源", "角色 项目 取值", (15, 21, 65), sources)
    title = f"{target.source.month}   生产排程报告   /   目标  {label(target)}"
    if base:
        month = base.source.month + " " if base.source.month != target.source.month else ""
        title += f"   /   基准  {month}{label(base)}"
    return Document(title, subtitle, tables)


def is_rate(t: Table, row: Row, i: int) -> bool:
    return t.headers[i].endswith("%") or (t.title == "总体指标" and row[1] == "%" and i in (2, 3))
