"""No real provider credentials or external requests in these tests."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.encoders import jsonable_encoder
from test_navigation import login
from test_reports import candidate, confirm
from test_task_store import comparison, counts

from app.reports.analysis import analyze
from app.reports.metrics import calculate, compare
from app.reports.models import ReportData, Section, Source
from app.scheduling.demo import example
from app.scheduling.engine import schedule
from app.scheduling.inputs import freeze

URL = "/api/v1/reports/analyze"
GOOD = {"highlights": ["gap_P1", "full_gap"], "recommendations": ["check_gap_P1"]}


def section(version=1):
    data = freeze("2027-01", version, example(200 if version == 1 else 250))
    rows = schedule(data, ("priority_first",)).candidates[0].rows
    source = Source(
        "TRIAL",
        "secret-task",
        3,
        1,
        "secret-candidate",
        ("priority_first",),
        data.month,
        "private-input",
        version,
        True,
        None,
        None,
        datetime.now(UTC),
    )
    return Section(source, calculate(data, rows), rows)


def single():
    return ReportData("TRIAL", datetime.now(UTC), section(), None, None)


def mock_model(monkeypatch, content, *, status=200, stop="stop"):
    monkeypatch.setenv("FORGEPILOT_DEEPSEEK_KEY", "fake-key")
    monkeypatch.setenv("FORGEPILOT_DEEPSEEK_MODEL", "deepseek-flash")
    calls = []

    @contextmanager
    def stream(method, url, **kwargs):
        calls.append(kwargs["json"])
        if content == "timeout":
            raise httpx.ReadTimeout("fake-key")
        yield httpx.Response(
            status,
            json={"choices": [{"message": {"content": content}, "finish_reason": stop}]},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx, "stream", stream)
    return calls


def test_valid_model_and_data_minimization(monkeypatch):
    calls = mock_model(monkeypatch, json.dumps(GOOD))
    result = analyze(single(), "deepseek")
    a = result.analysis
    assert a.mode == "ai" and a.model == "deepseek-flash" and not a.fallback_reason
    assert "私有试算" in a.summary.text and "87.5%" in a.summary.text
    assert "产品 C 缺 100 件" in a.findings[0].text and "L2" in a.findings[0].text
    assert a.findings[0].references == a.recommendations[0].references == ("P1", "P1R")
    assert a.evidence["P1"].value == 100 and a.comparison is None
    assert len(calls) == 1
    sent = json.dumps(calls)
    assert all(
        k not in sent
        for k in ["secret-task", "secret-candidate", "private-input", "fake-key", "rows"]
    )
    assert calls[0]["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ("timeout", "timeout"),
        ("garbage", "invalid_output"),
        ("x" * 66000, "invalid_output"),
        (json.dumps({**GOOD, "text": "生产 99999 件"}), "invalid_output"),
        (json.dumps({**GOOD, "highlights": ["gap_P99"]}), "invalid_evidence"),
        (json.dumps({**GOOD, "highlights": ["gap_P1", "gap_P1"]}), "invalid_evidence"),
        (
            json.dumps({"highlights": ["full_gap"], "recommendations": ["check_full_gap"]}),
            "invalid_evidence",
        ),
        (json.dumps({**GOOD, "recommendations": ["check_covered"]}), "invalid_evidence"),
        (
            json.dumps({**GOOD, "highlights": ["gap_P1"], "recommendations": ["check_full_gap"]}),
            "invalid_evidence",
        ),
    ],
)
def test_reject_untrusted_prose_and_references(monkeypatch, payload, reason):
    mock_model(monkeypatch, payload)
    report = single()
    result = analyze(report, "deepseek")
    assert result.report is report
    assert result.analysis.mode == "fallback" and result.analysis.fallback_reason == reason
    assert result.analysis.findings == analyze(report, "demo").analysis.findings
    assert "fake-key" not in str(result) and "99999 件" not in str(result)


def test_no_provider_and_unavailable(monkeypatch):
    mock_model(monkeypatch, "not used", status=503)
    assert analyze(single(), "deepseek").analysis.fallback_reason == "service_error"
    mock_model(monkeypatch, json.dumps(GOOD), stop="length")
    assert analyze(single(), "deepseek").analysis.fallback_reason == "invalid_output"
    monkeypatch.delenv("FORGEPILOT_DEEPSEEK_KEY")
    assert analyze(single(), "deepseek").analysis.fallback_reason == "not_configured"


def test_comparison_evidence_can_be_recomputed():
    a, b = section(), section(2)
    report = ReportData("COMPARISON", datetime.now(UTC), b, a, compare(a.indicators, b.indicators))
    result = analyze(report, "demo").analysis
    assert result.mode == "rules" and "+12.5 个百分点" in result.comparison.text
    assert result.evidence["C1"].value == -100 and result.evidence["L1_daily_capacity"].value == 50
    for item in [result.summary, result.comparison, *result.findings, *result.recommendations]:
        assert item.references and all(k in result.evidence for k in item.references)
    for evidence in result.evidence.values():
        value = jsonable_encoder(report)
        for part in evidence.path.split("."):
            value = value[part]
        assert value == evidence.value


def test_analysis_read_only_and_scoped(turn, other_turn, monkeypatch):
    api = login(turn)
    t = comparison(api, turn)
    formal = confirm(api, t, turn)
    baseline = candidate(t)
    calls = mock_model(monkeypatch, "timeout")
    prior = counts(t["id"])
    body = {"target": formal, "baseline": baseline}
    rules = api.post(URL, json=body).json()
    assert (
        rules["analysis"]["mode"] == "rules" and "正式计划" in rules["analysis"]["summary"]["text"]
    )
    assert api.post(URL, json={**body, "provider": "custom"}).status_code == 422
    assert api.post(URL, json={**body, "summary": "fake"}).status_code == 422
    body["provider"] = "deepseek"
    assert login(other_turn).post(URL, json=body).status_code == 404
    assert not calls
    failed = api.post(URL, json=body).json()
    assert failed["analysis"]["fallback_reason"] == "timeout" and len(calls) == 1
    for key in ("baseline", "target", "delta"):
        assert failed["report"][key] == rules["report"][key]
    assert counts(t["id"]) == prior
