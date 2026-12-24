"""Produce checkable statements from a frozen ReportData, with no database access."""

from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from .models import PreviewRequest, ReportData, RequestModel, Summary

type Provider = Literal["demo", "deepseek"]


class AnalysisRequest(PreviewRequest):
    provider: Provider = "demo"


class Outline(RequestModel):
    highlights: list[str] = Field(min_length=1, max_length=4)
    recommendations: list[str] = Field(min_length=1, max_length=2)


@dataclass(frozen=True)
class Evidence:
    path: str
    value: int | float | str | None
    unit: str


@dataclass(frozen=True)
class Statement:
    text: str
    references: tuple[str, ...]


@dataclass(frozen=True)
class Analysis:
    requested: Provider
    mode: Literal["rules", "ai", "fallback"]
    model: str | None
    fallback_reason: str | None
    summary: Statement
    findings: tuple[Statement, ...]
    comparison: Statement | None
    recommendations: tuple[Statement, ...]
    evidence: dict[str, Evidence]
    prompt_version: str = "1.0"


@dataclass(frozen=True)
class AnalyzedReport:
    report: ReportData
    analysis: Analysis


def pct(value: float | None) -> str:
    return "不适用" if value is None else f"{value:.2f}".rstrip("0").rstrip(".") + "%"


def pp(value: float | None) -> str:
    return (
        "不适用"
        if value is None
        else ("不变" if not value else f"{value:+.2f}".rstrip("0").rstrip(".") + " 个百分点")
    )


def overview(month: str, s: Summary, kind: str) -> Statement:
    return Statement(
        f"{month} {kind}中，需求为 {s.demand} 件，计划排产 {s.produced} 件，缺口 {s.shortage} 件，"
        f"满足率 {pct(s.fulfillment_pct)}。可用产能 {s.capacity} 件，利用率 {pct(s.utilization_pct)}。",
        ("M01", "M02", "M03", "M04", "M05", "M06"),
    )


class Catalog:
    """Only facts true for this report and applicable actions are eligible for selection."""

    def __init__(self, report: ReportData) -> None:
        self.evidence: dict[str, Evidence] = {}
        self.facts: dict[str, Statement] = {}
        self.advice: dict[str, Statement] = {}
        self.links: dict[str, str] = {}
        self.comparison: Statement | None = None
        src = report.target.source
        stats = report.target.indicators
        s = stats.summary
        label = (
            "正式计划" if src.kind == "FORMAL" else ("私有试算" if src.simulation else "候选试算")
        )
        self.summary = overview(src.month, s, label)
        root = "target.indicators."
        for i, key in enumerate(
            (
                "demand",
                "produced",
                "shortage",
                "fulfillment_pct",
                "capacity",
                "utilization_pct",
                "remaining",
                "spread",
            ),
            1,
        ):
            self.evidence[f"M{i:02}"] = Evidence(
                root + "summary." + key, getattr(s, key), "%" if key.endswith("_pct") else "件"
            )
        if s.shortage and not s.remaining:
            self.add(
                "full_gap",
                "现有产能已排满，仍有未满足的需求。",
                ("M03", "M05", "M07"),
                "先试算增加开工日或提高相关产线日产能，再比较缺口。",
            )
        elif s.shortage:
            self.add(
                "spare_gap",
                f"尚有 {s.remaining} 件名义余量，同时存在缺口。空余产能未必适用于缺货产品。",
                ("M03", "M07"),
                "核对缺口产品可以使用哪些产线，再检查这些产线的逐日余量。",
            )
        else:
            self.add(
                "covered",
                "当前计划已覆盖全部需求。",
                ("M01", "M02", "M03"),
                "复核各产品交付优先级和需求数量，确认是否仍有未录入订单。",
            )
        # Cap the prompt, never the underlying numeric report.
        gaps = sorted(
            ((k, p) for k, p in stats.products.items() if p.shortage),
            key=lambda item: (-item[1].shortage, item[0]),
        )
        for i, (code, p) in enumerate(gaps[:4], 1):
            ref = f"P{i}"
            self.evidence[ref] = Evidence(root + f"products.{code}.shortage", p.shortage, "件")
            refs = [ref]
            detail = ""
            if p.reason:
                self.evidence[ref + "R"] = Evidence(
                    root + f"products.{code}.reason", p.reason, "说明"
                )
                refs.append(ref + "R")
                detail = "。" + p.reason.split("，", 1)[-1] if len(p.reason) <= 240 else ""
            self.add(
                "gap_" + ref,
                f"产品 {code} 缺 {p.shortage} 件{detail}。",
                tuple(refs),
                f"核对产品 {code} 的交付优先级，试算调整后再检查其他产品的缺口。",
            )
        if not s.remaining and not s.shortage:
            self.add(
                "no_buffer",
                "开工日产能已全部安排，没有剩余产能。",
                ("M05", "M07"),
                "试算关键产线停机时的交付风险，保留备用方案。",
            )
        if s.spread:
            self.add(
                "spread",
                f"最高与最低开工日产量相差 {s.spread} 件。",
                ("M08",),
                "对照均衡生产方案，检查能否在不增加缺口的前提下降低日波动。",
            )
        if report.baseline and report.delta:
            base = report.baseline.indicators.summary
            d = report.delta.summary
            for key in ("produced", "shortage", "capacity", "fulfillment_pp", "utilization_pp"):
                self.evidence["D_" + key] = Evidence(
                    "delta.summary." + key,
                    getattr(d, key),
                    "百分点" if key.endswith("_pp") else "件",
                )
            for key in ("produced", "fulfillment_pct", "capacity"):
                self.evidence["B_" + key] = Evidence(
                    "baseline.indicators.summary." + key,
                    getattr(base, key),
                    "%" if key.endswith("_pct") else "件",
                )
            self.comparison = Statement(
                f"基准 → 目标，产能 {base.capacity} → {s.capacity} 件，排产 {base.produced} → {s.produced} 件"
                f"（{d.produced:+} 件），缺口变化 {d.shortage:+} 件。满足率 {pct(base.fulfillment_pct)} → "
                f"{pct(s.fulfillment_pct)}（{pp(d.fulfillment_pp)}），利用率{pp(d.utilization_pp)}。",
                (
                    "B_capacity",
                    "M05",
                    "B_produced",
                    "M02",
                    "D_produced",
                    "D_shortage",
                    "B_fulfillment_pct",
                    "M04",
                    "D_fulfillment_pp",
                    "D_utilization_pp",
                ),
            )
            changes = sorted(
                ((k, v) for k, v in report.delta.products.items() if v.shortage),
                key=lambda item: (-abs(item[1].shortage), item[0]),
            )
            for i, (code, v) in enumerate(changes[:3], 1):
                ref = f"C{i}"
                self.evidence[ref] = Evidence(f"delta.products.{code}.shortage", v.shortage, "件")
                self.add(
                    "change_" + ref,
                    f"与基准相比，产品 {code} 的缺口{'增加' if v.shortage > 0 else '减少'}了 {abs(v.shortage)} 件。",
                    (ref,),
                    f"结合两版需求和逐线排产，核对产品 {code} 缺口变化的原因。",
                )
            changed_lines = sorted(
                ((k, v) for k, v in report.delta.lines.items() if v.capacity),
                key=lambda item: (-abs(item[1].capacity), item[0]),
            )
            for i, (code, line) in enumerate(changed_lines[:2], 1):
                refs = []
                for field, unit in (
                    ("daily_capacity", "件/天"),
                    ("capacity", "件"),
                    ("produced", "件"),
                ):
                    ref = f"L{i}_{field}"
                    self.evidence[ref] = Evidence(
                        f"delta.lines.{code}.{field}", getattr(line, field), unit
                    )
                    refs.append(ref)
                self.add(
                    f"line_{i}",
                    f"产线 {code} 的日产能变化 {line.daily_capacity:+} 件，"
                    f"月产能变化 {line.capacity:+} 件，排产量变化 {line.produced:+} 件。",
                    tuple(refs),
                    f"复核产线 {code} 的开工日和日产能，确认能否兑现计划。",
                )
            if d.capacity:
                self.add(
                    "capacity_change",
                    f"总产能变化 {d.capacity:+} 件，总排产变化 {d.produced:+} 件。",
                    ("D_capacity", "D_produced"),
                    "对照两版开工日与产线日产能，核实产能变化来源。",
                )

    def add(self, key: str, text: str, refs: tuple[str, ...], advice: str) -> None:
        self.facts[key] = Statement(text, refs)
        self.advice["check_" + key] = Statement(advice, refs)
        self.links["check_" + key] = key

    def rules(self) -> Outline:
        facts = list(self.facts)[:4]
        if self.comparison and len(self.facts) > 4:
            extra = next(
                (k for k in self.facts if k.startswith(("change_", "line_", "capacity_change"))),
                None,
            )
            if extra and extra not in facts:
                facts[-1] = extra
        return Outline(highlights=facts, recommendations=["check_" + k for k in facts[:2]])

    def validate(self, outline: Outline) -> None:
        facts = outline.highlights
        tips = outline.recommendations
        if (
            len(set(facts)) != len(facts)
            or len(set(tips)) != len(tips)
            or not set(facts) <= self.facts.keys()
            or any(self.links.get(t) not in facts for t in tips)
            or (self.evidence["M03"].value and not any(k.startswith("gap_") for k in facts))
        ):
            raise ValueError("无效的证据选择")


def analyze(report: ReportData, provider: Provider) -> AnalyzedReport:

    catalog = Catalog(report)
    outline = catalog.rules()
    reason = None
    model = None
    mode: Literal["rules", "ai", "fallback"] = "rules"
    if provider == "deepseek":
        from .deepseek import Unavailable, select

        try:
            proposal, model = select(catalog)
            catalog.validate(proposal)
            outline = proposal
            mode = "ai"
        except Unavailable as exc:
            reason = exc.reason
            mode = "fallback"
        except ValueError:
            reason = "invalid_evidence"
            mode = "fallback"
    return AnalyzedReport(
        report,
        Analysis(
            provider,
            mode,
            model if mode == "ai" else None,
            reason,
            catalog.summary,
            tuple(catalog.facts[k] for k in outline.highlights),
            catalog.comparison,
            tuple(catalog.advice[k] for k in outline.recommendations),
            catalog.evidence,
        ),
    )
