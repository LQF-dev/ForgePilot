import os
import time
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint

from app import audit, auth, chat, members, monitoring
from app.db import engine, verify_target
from app.inputs import drafts
from app.inputs import router as inputs
from app.planning import router as planning
from app.reports import chat as report_chat
from app.reports import router as reports
from app.scheduling import router as scheduling
from app.worker_health import worker_state

app = FastAPI(title="ForgePilot", version="0.6.4")
app.include_router(auth.router)
app.include_router(monitoring.router)
app.include_router(audit.router)
app.include_router(members.router)
app.include_router(chat.router)
app.include_router(inputs.router)
app.include_router(drafts.router)
app.include_router(scheduling.router)
app.include_router(planning.router)
app.include_router(report_chat.router)
app.include_router(reports.router)


@app.middleware("http")
async def protect(request: Request, call_next: RequestResponseEndpoint) -> Response:
    if (
        request.url.path.startswith("/api/v1/")
        and request.method != "GET"
        and request.headers.get("X-ForgePilot") != "web"
    ):
        return JSONResponse({"detail": "缺少请求标识"}, 403)
    request.state.trace = uuid4().hex
    start = time.monotonic()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
    finally:
        if hasattr(request.state, "profile") and not request.url.path.startswith("/api/v1/monitor"):
            await run_in_threadpool(
                monitoring.observe, request, status, round((time.monotonic() - start) * 1000)
            )
    response.headers["X-Trace-Id"] = request.state.trace
    if response.status_code >= 400 or request.url.path.startswith("/api/v1/reports/"):
        await run_in_threadpool(audit.response_event, request, response.status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc: RequestValidationError) -> Response:
    if request.url.path.startswith("/api/v1/reports"):
        return JSONResponse({"detail": "请检查报告来源编号、版本、分析服务和导出格式参数。"}, 422)
    if request.url.path.startswith("/api/v1/tasks"):
        return JSONResponse({"detail": "请检查会话编号、幂等键、动作、版本及参数"}, 422)
    if request.url.path.startswith("/api/v1/scheduling/"):
        return JSONResponse({"detail": "请检查月份、正整数输入版本和排程策略列表"}, 422)
    if request.url.path.startswith("/api/v1/inputs/") or request.url.path.endswith("/draft"):
        return JSONResponse({"detail": "请核对编号、整数数量、产品是否重复及日期格式"}, 422)
    return JSONResponse({"detail": "请检查字段长度、用户名格式和请求参数"}, 422)


@app.get("/api/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/health/worker")
def worker_health() -> dict[str, str]:
    try:
        with engine.connect() as conn:
            verify_target(conn)
            return {"state": worker_state(conn)}
    except (SQLAlchemyError, RuntimeError):
        raise HTTPException(503, "无法确认后台服务状态") from None


@app.get("/api/health/ready")
def ready() -> dict[str, object]:
    try:
        with engine.connect() as conn:
            verify_target(conn)
            revision = conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            if revision != "0014":
                raise RuntimeError("Unexpected revision")
            worker = worker_state(conn) == "online"
            roles = []
            name = None
            if os.getenv("FORGEPILOT_MODE") == "demo":
                name = conn.exec_driver_sql(
                    "SELECT name FROM workspace WHERE id='demo'"
                ).scalar_one()
                roles = list(
                    conn.exec_driver_sql(
                        "SELECT label FROM workspace_role WHERE workspace_id='demo' ORDER BY code"
                    ).scalars()
                )
            return {
                "status": "ready",
                "revision": revision,
                "worker": worker,
                "workspace": name,
                "roles": roles,
            }
    except (SQLAlchemyError, RuntimeError):
        raise HTTPException(503, "Database or migration not ready") from None
