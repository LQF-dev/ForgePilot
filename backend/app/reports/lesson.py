"""Offline arithmetic by default. --live reads the signed-in user's existing snapshots."""

import argparse
import json
from dataclasses import asdict
from datetime import UTC, datetime
from getpass import getpass
from pathlib import Path
from typing import Any

import httpx

from app.scheduling.demo import example
from app.scheduling.engine import schedule
from app.scheduling.inputs import freeze

from .analysis import Provider, analyze
from .document import NAMES
from .export import Format, render
from .metrics import calculate, compare
from .models import ReportData, Section, Source

Doc = dict[str, Any]


def rate(n: float | None) -> str:
    return "不适用" if n is None else f"{n:g}%"


def show(title: str, stats: Doc) -> None:
    s = stats["summary"]
    print("\n" + title)
    print(
        f"需求 {s['demand']}，排产 {s['produced']}，缺口 {s['shortage']}，满足率 {rate(s['fulfillment_pct'])}"
    )
    print(
        f"产能 {s['capacity']}，剩余 {s['remaining']}，利用率 {rate(s['utilization_pct'])}，日产极差 {s['spread']}"
    )
    for code, p in stats["products"].items():
        print(
            f"  产品 {code}   排产 {p['produced']} / 需求 {p['demand']}   缺 {p['shortage']}   满足率 {rate(p['fulfillment_pct'])}"
        )
    for group in ("lines", "days"):
        for key, r in stats[group].items():
            print(
                f"  {key}   排产 {r['produced']} / 产能 {r['capacity']}   剩余 {r['remaining']}   利用率 {rate(r['utilization_pct'])}"
            )


def changes(delta: Doc) -> None:
    print("\n变化（目标 − 基准）")
    for group in ("summary", "products", "lines", "days"):
        items = {"总体": delta[group]} if group == "summary" else delta[group]
        for key, r in items.items():
            parts = []
            for field, label in (
                ("demand", "需求"),
                ("capacity", "产能"),
                ("produced", "排产"),
                ("shortage", "缺口"),
                ("fulfillment_pp", "满足率"),
                ("utilization_pp", "利用率"),
            ):
                if field in r:
                    value = r[field]
                    parts.append(
                        label
                        + (
                            "不适用"
                            if value is None
                            else f"{value:+g}" + (" 个百分点" if field.endswith("_pp") else " 件")
                        )
                    )
            print(" ", key, "，".join(parts))


def print_analysis(analysis: Doc) -> None:
    label = {
        "rules": "本地规则",
        "ai": "AI 选取重点与建议",
        "fallback": "模型不可用或结果未通过校验，已使用本地规则",
    }
    print(
        "\n报告分析 ·",
        label[analysis["mode"]],
        analysis["model"] or analysis["fallback_reason"] or "",
    )
    for title, items in (
        ("摘要", [analysis["summary"]]),
        ("分析", analysis["findings"]),
        ("对比", [analysis["comparison"]]),
        ("建议", analysis["recommendations"]),
    ):
        for item in items:
            if item:
                print(title, "·", item["text"], "[" + ", ".join(item["references"]) + "]")
    print("证据示例 M03", analysis["evidence"]["M03"])


def save_download(name: str, data: bytes) -> None:
    directory = Path(__file__).resolve().parents[3] / ".local" / "reports"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (datetime.now().strftime("%Y%m%d-%H%M%S-%f-") + Path(name).name)
    with path.open("xb") as file:
        file.write(data)
    print("已导出", path)


def demo(provider: Provider | None = None, fmt: Format | None = None) -> None:
    print("离线样例 · 2027-01 · 每天 L1 增加 50 件，开工两天")
    versions: list[Section] = []
    now = datetime.now(UTC)
    for version, limit in enumerate((200, 250), 1):
        data = freeze("2027-01", version, example(limit))
        candidate = schedule(data, ("priority_first",)).candidates[0]
        stats = calculate(data, candidate.rows)
        source = Source(
            "TRIAL",
            "example",
            version,
            version,
            "example",
            tuple(candidate.strategies),
            data.month,
            f"{data.month}-v{version}",
            version,
            False,
            None,
            None,
            now,
        )
        versions.append(Section(source, stats, candidate.rows))
        show(f"v{version} · L1 日产能 {limit}", asdict(stats))
    base, target = versions
    delta = compare(base.indicators, target.indicators)
    changes(asdict(delta))
    if provider or fmt:
        report = ReportData("COMPARISON", now, target, base, delta)
        result = analyze(report, provider or "demo")
        print_analysis(asdict(result.analysis))
        if fmt:
            save_download(*render(result, fmt))


def choose(items: list[Doc], prompt: str, optional: bool = False) -> Doc | None:
    while True:
        value = input(prompt).strip()
        if optional and not value:
            return None
        if value.isdecimal() and len(value) <= 10 and 1 <= int(value) <= len(items):
            return dict(items[int(value) - 1]["ref"])
        print("请输入列表中的序号。")


def live(raw: bool, provider: Provider | None = None, fmt: Format | None = None) -> None:
    with httpx.Client(
        base_url="http://127.0.0.1:15173/api/v1/",
        headers={"X-ForgePilot": "web"},
        trust_env=False,
        timeout=35,
    ) as client:
        login = client.post(
            "auth/login",
            json={"username": input("学习账号：").strip(), "password": getpass("密码：")},
        )
        if not login.is_success:
            raise SystemExit("登录失败，请检查账号和密码。")
        try:
            items = client.get("reports/sources").raise_for_status().json()
            if not items:
                raise SystemExit("没有已生成的方案，请先在排程工作台完成一次排程。")
            for i, row in enumerate(items, 1):
                kind = (
                    "正式"
                    if "plan_id" in row["ref"]
                    else ("私有试算" if row["simulation"] else "候选")
                )
                names = " / ".join(NAMES.get(s, s) for s in row["strategies"])
                print(
                    f"{i}. {row['month']} {kind} #{row['task_id'][:8]} r{row['revision']} {row['input_id']} {names}"
                )
            target = choose(items, "目标序号（调整后）：")
            baseline = choose(items, "基准序号（调整前，直接回车看单份）：", True)
            body = {"target": target, "baseline": baseline}
            if fmt:
                response = client.post(
                    "reports/export",
                    json={**body, "provider": provider or "demo", "format": fmt},
                    timeout=120,
                )
            elif provider:
                response = client.post("reports/analyze", json={**body, "provider": provider})
            else:
                response = client.post("reports/preview", json=body)
            if not response.is_success:
                raise SystemExit(response.json().get("detail", "读取失败"))
            if fmt:
                print("分析模式", response.headers.get("X-Analysis-Mode"))
                name = response.headers["Content-Disposition"].split('"')[1]
                save_download(name, response.content)
                return
            result = response.json()
            if raw:
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return
            analysis = result.get("analysis")
            if analysis:
                result = result["report"]
            for key, label in (("baseline", "基准"), ("target", "目标")):
                if part := result[key]:
                    src = part["source"]
                    show(
                        f"{label} · {src['kind']} · {src['input_id']} · r{src['revision']}",
                        part["indicators"],
                    )
            if result["delta"]:
                changes(result["delta"])
            if analysis:
                print_analysis(analysis)
        finally:
            client.post("auth/logout")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument(
        "--export", choices=("xlsx", "pdf", "both"), help="导出 Excel、PDF 或双格式压缩包"
    )
    parser.add_argument(
        "--analysis", choices=("demo", "deepseek"), help="选择本地规则或调用 DeepSeek 分析"
    )
    args = parser.parse_args()
    if args.live:
        try:
            live(args.json, args.analysis, args.export)
        except httpx.HTTPError as exc:
            raise SystemExit("无法访问报告接口，请检查 ForgePilot 开发服务和版本。") from exc
    else:
        demo(args.analysis, args.export)
