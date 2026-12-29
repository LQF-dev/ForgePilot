"""Read-only report endpoints. Only explicit analysis can contact a model."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.planning.service import session
from app.planning.store import Doc

from .analysis import AnalysisRequest, AnalyzedReport, analyze
from .center import Filter, archive, detail
from .export import MIME, ExportRequest, render
from .jobs import download
from .models import PreviewRequest, ReportData
from .pdf import FontUnavailable
from .sources import build, display_choices

router = APIRouter(prefix="/api/v1/reports", tags=["排程报告"])


@router.get("/sources")
def sources(request: Request) -> list[Doc]:
    """Offer each generation and confirmation, without listing identical copies from select/finish."""
    with session(request) as store:
        return display_choices(store)


@router.post("/preview")
def preview(request: Request, body: PreviewRequest) -> ReportData:
    """Read a candidate or a confirmed plan and optionally compare with a fixed baseline."""
    with session(request) as store:
        return build(store, body)


@router.post("/analyze")
def analysis(request: Request, body: AnalysisRequest) -> AnalyzedReport:
    """Resolve and validate all facts before releasing the connection and requesting analysis."""
    with session(request) as store:
        report = build(store, body)
    from app.spans import target

    with target("user", store.user):
        return analyze(report, body.provider)


@router.post(
    "/export",
    response_class=Response,
    responses={
        200: {
            "content": {
                mime: {"schema": {"type": "string", "format": "binary"}} for mime in MIME.values()
            }
        }
    },
)
def export(request: Request, body: ExportRequest) -> Response:
    result = analysis(request, body)
    try:
        name, data = render(result, body.format)
    except FontUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    return Response(
        content=data,
        media_type=MIME[body.format],
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
            "X-Analysis-Mode": result.analysis.mode,
        },
    )


@router.get("/{rid}/files/{fmt}", response_class=Response)
def file(request: Request, rid: str, fmt: Literal["xlsx", "pdf"]) -> Response:
    with session(request) as store:
        content = download(store, rid, fmt)
    return Response(
        content,
        media_type=MIME[fmt],
        headers={"Content-Disposition": f'attachment; filename="ForgePilot-{rid}.{fmt}"'},
    )


@router.get("")
def index(
    request: Request,
    month: str | None = Query(default=None, pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$"),
    status: Filter | None = None,
    offset: int = Query(0, ge=0, le=2147483647),
    limit: int = Query(12, ge=1, le=50),
) -> Doc:
    with session(request) as store:
        return archive(store, month, status, offset, limit)


@router.get("/{rid}")
def preview_saved(request: Request, rid: str) -> Doc:
    with session(request) as store:
        return detail(store, rid)
