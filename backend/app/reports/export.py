"""Synchronous download. One immutable report, one analysis, one or two renderers."""

from io import BytesIO
from typing import Literal
from zipfile import ZipFile

from .analysis import AnalysisRequest, AnalyzedReport
from .document import assemble
from .excel import excel
from .pdf import pdf

type Format = Literal["xlsx", "pdf", "both"]


class ExportRequest(AnalysisRequest):
    format: Format


MIME = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
    "both": "application/zip",
}


def render(result: AnalyzedReport, fmt: Format) -> tuple[str, bytes]:
    doc = assemble(result)
    r = result.report
    name = f"ForgePilot-{r.target.source.month}-{r.kind.lower()}"
    if fmt == "xlsx":
        return name + ".xlsx", excel(doc)
    if fmt == "pdf":
        return name + ".pdf", pdf(doc)
    out = BytesIO()
    with ZipFile(out, "w") as archive:
        archive.writestr(name + ".xlsx", excel(doc))
        archive.writestr(name + ".pdf", pdf(doc))
    return name + ".zip", out.getvalue()
