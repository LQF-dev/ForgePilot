"""Open output independently to verify values, provenance and page breaks."""

import json
from dataclasses import replace
from datetime import datetime
from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook
from pypdf import PdfReader
from test_navigation import login
from test_report_analysis import GOOD, mock_model, section, single
from test_reports import candidate, confirm
from test_task_store import comparison, counts

from app.reports.analysis import analyze
from app.reports.document import Document, Table
from app.reports.excel import excel
from app.reports.export import MIME, render
from app.reports.metrics import compare
from app.reports.pdf import pdf

URL = "/api/v1/reports/export"


def unpack(data):
    with ZipFile(BytesIO(data)) as z:
        assert len(z.namelist()) == 2
        x, p = z.namelist()
        assert x.endswith(".xlsx") and p.endswith(".pdf")
        return load_workbook(BytesIO(z.read(x))), PdfReader(BytesIO(z.read(p)))


def read(pdf):
    return "".join(p.extract_text() for p in pdf.pages).replace("\n", "").replace(" ", "")


def test_comparison_files():
    a, b = section(), section(2)
    report = replace(
        single(), kind="COMPARISON", target=b, baseline=a, delta=compare(a.indicators, b.indicators)
    )
    name, out = render(analyze(report, "demo"), "both")
    assert name.endswith("-comparison.zip")
    book, reader = unpack(out)
    assert len(book.sheetnames) == 15
    s = book["总体指标"]
    assert (s["C7"].value, s["D7"].value, s["E7"].value) == (1, 0.875, 12.5)
    assert s["D7"].number_format == "0.00%" and "%" not in s["E7"].number_format
    assert s.freeze_panes == "B4" and s.auto_filter.ref
    for sheet, qty in [("目标排程", 800), ("基准排程", 700)]:
        rows = list(book[sheet].values)[3:]
        assert isinstance(rows[0][0], datetime) and sum(x[3] for x in rows) == qty
    assert book["产品差异"]["E6"].value == -100
    assert book["产线差异"]["C4"].value == 50
    assert book["逐日差异"]["C4"].value == 50
    assert any(row[0] == "C1" and row[1] == -100 for row in book["证据索引"].values)
    text = read(reader)
    assert all(
        x in text
        for x in (
            "私有试算",
            "产品C的缺口减少了100件",
            "87.5%",
            "12.5",
            "-100",
            "目标排程",
            "基准排程",
            "证据索引",
            "版本来源",
        )
    )
    assert all("生产排程报告" in p.extract_text() for p in reader.pages)


def test_single_ai_both_files(monkeypatch):
    calls = mock_model(monkeypatch, json.dumps(GOOD))
    book, reader = unpack(render(analyze(single(), "deepseek"), "both")[1])
    assert len(calls) == 1 and len(book.sheetnames) == 8
    assert "产品差异" not in book and "基准排程" not in book
    assert "AI 分析" in book["分析摘要"]["A2"].value
    assert "产品 C 缺 100 件" in book["分析摘要"]["B5"].value
    assert "产品C缺100件" in read(reader)


def test_page_breaks_and_untrusted_text():
    table = Table(
        "明细",
        ("编号", "说明"),
        (20, 60),
        [("=1+2", "https://example.org"), ("无", None)]
        + [(n, "明细内容") for n in range(120)]
        + [("长文本", "中文" * 2500 + "结束标记")],
    )
    doc = Document("标题", "说明", [table])
    ws = load_workbook(BytesIO(excel(doc))).active
    assert ws["A4"].data_type == "s" and not ws["B4"].hyperlink
    assert ws["B5"].value == "不适用"
    reader = PdfReader(BytesIO(pdf(doc)))
    assert len(reader.pages) > 4
    assert all("编号" in p.extract_text() for p in reader.pages)
    assert "结束标记" in read(reader)


def test_download_scoped_and_read_only(turn, other_turn, monkeypatch):
    api = login(turn)
    t = comparison(api, turn)
    body = {
        "target": confirm(api, t, turn),
        "baseline": candidate(t),
        "provider": "deepseek",
        "format": "both",
    }
    calls = mock_model(monkeypatch, "timeout")
    prior = counts(t["id"])
    assert login(other_turn).post(URL, json=body).status_code == 404
    assert api.post(URL, json={**body, "format": "html"}).status_code == 422
    assert api.post(URL, json={**body, "path": "user-path"}).status_code == 422
    assert not calls
    response = api.post(URL, json=body)
    assert response.status_code == 200 and len(calls) == 1
    assert response.headers["X-Analysis-Mode"] == "fallback"
    assert response.headers["Content-Type"] == MIME["both"]
    assert "no-store" in response.headers["Cache-Control"]
    book, reader = unpack(response.content)
    assert "正式计划" in book["总体指标"]["A1"].value
    assert "降级为本地规则" in read(reader)
    for fmt in ("xlsx", "pdf"):
        response = api.post(URL, json={"target": body["target"], "format": fmt})
        assert response.headers["content-type"] == MIME[fmt]
        assert response.headers["content-disposition"].endswith(f'-formal.{fmt}"')
    assert counts(t["id"]) == prior and len(calls) == 1
