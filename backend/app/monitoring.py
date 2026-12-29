"""Operational data is scoped to one workspace. No raw URLs, bodies, or headers."""

import hashlib
import json
import logging
import os
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.auth import identify
from app.db import engine, verify_target
from app.providers import models
from app.scheduling.engine import ALGORITHM_VERSION

router = APIRouter(prefix="/api/v1/monitor")
Doc = dict[str, Any]
log = logging.getLogger(__name__)
REF = re.compile(r"[a-f0-9]{32}|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")


def runtime() -> Doc:
    config = {
        "models": models(),
        "algorithm": ALGORITHM_VERSION,
        "solver": "external" if os.getenv("FORGEPILOT_SOLVER_URL", "").strip() else "local",
    }
    version = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:12]
    return {
        "version": version,
        "solver": config["solver"],
        "algorithm": ALGORITHM_VERSION,
        "providers": sorted(models()),
    }


def observe(request: Request, status: int, elapsed: int) -> None:
    profile = request.state.profile
    route = request.scope["route"].path
    resource = getattr(request.state, "resource", None)
    if not resource:
        for key in ("rid", "tid", "draft_id", "row_id"):
            candidate = str(request.path_params.get(key, ""))
            if REF.fullmatch(candidate):
                resource = candidate
                break
    data = {
        "trace": request.state.trace,
        "w": profile["workspace_id"],
        "u": profile["id"],
        "method": request.method,
        "route": route,
        "resource": resource,
        "status": status,
        "elapsed": elapsed,
        "version": runtime()["version"],
    }
    log.info(
        "trace_id=%s route=%s status=%s elapsed_ms=%s resource=%s",
        data["trace"],
        route,
        status,
        elapsed,
        resource,
    )
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout='800ms'")
            conn.execute(
                text("""INSERT INTO runtime_request(trace_id,workspace_id,actor_id,method,route,resource,status,elapsed_ms,config_version)
            VALUES(:trace,:w,:u,:method,:route,:resource,:status,:elapsed,:version)"""),
                data,
            )
    except SQLAlchemyError:
        log.warning("Metric unavailable trace_id=%s", data["trace"])


def prune() -> None:
    with engine.begin() as conn:
        verify_target(conn)
        conn.exec_driver_sql("""DELETE FROM runtime_request WHERE trace_id IN
         (SELECT trace_id FROM runtime_request WHERE recorded_at<now()-interval '7 days' ORDER BY recorded_at LIMIT 5000)""")


def alerts(http: Doc, chat: Doc, live: Doc) -> list[str]:
    warnings = []
    if not live["worker"]:
        warnings.append("Worker 心跳超过 20 秒或尚未启动，请检查后台进程。")
    if live["oldest"] >= 30:
        warnings.append("有就绪作业等待超过 30 秒，请检查并发槽和 Worker 日志。")
    if live["attention"]:
        warnings.append("外部作业多次未能核实，请按任务编号查看核查记录。")
    if live["expired"]:
        warnings.append("存在已过租约的作业，请检查 Worker 是否接管。")
    if live["missing"]:
        warnings.append("运行中的任务缺少对应作业，请先核对操作记录，避免重复下发。")
    if http["n"] >= 10 and http["errors"] * 100 >= 5 * http["n"]:
        warnings.append("接口 5xx 比例达到 5%，请查询失败请求。")
    if chat["samples"] >= 5 and chat["p95"] > 5000:
        warnings.append("聊天首字 P95 超过 5 秒，请区分排队与模型耗时。")
    return warnings


LIVE = """WITH tasks AS (SELECT id,status,state FROM planning_task WHERE workspace_id=:w),
queue AS (
 SELECT t.status,t.created_at AS due,NULL::timestamptz AS lease,false AS attention,false AS checking
 FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id JOIN chat_user u ON u.id=c.owner_id
 WHERE u.workspace_id=:w AND t.status IN ('queued','streaming')
 UNION ALL SELECT j.status,j.available_at,j.lease_until,j.check_after IS NOT NULL AND j.check_count>=5,j.check_after IS NOT NULL
 FROM planning_job j JOIN tasks t ON t.id=j.task_id WHERE j.status IN ('queued','retry','running','unknown') OR j.check_after IS NOT NULL
 UNION ALL SELECT j.status,j.available_at,j.lease_until,false,false FROM report_job j JOIN report_run r ON r.id=j.report_id
 JOIN tasks t ON t.id=r.task_id WHERE j.status IN ('queued','retry','running'))
 SELECT EXISTS(SELECT 1 FROM worker_heartbeat WHERE name='default' AND seen_at>now()-interval '20 seconds') AS worker,
 count(*) FILTER(WHERE status='queued') AS queued,count(*) FILTER(WHERE status='retry') AS retry,
 count(*) FILTER(WHERE status IN ('running','streaming')) AS running,
 count(*) FILTER(WHERE attention) AS attention,count(*) FILTER(WHERE checking) AS checking,
 count(*) FILTER(WHERE lease<now()) AS expired,
 coalesce(max(extract(epoch from now()-due)) FILTER(WHERE status IN ('queued','retry') AND due<=now()),0)::int AS oldest,
 (SELECT count(*) FROM tasks t WHERE status='running'
 AND NOT EXISTS(SELECT 1 FROM planning_job p WHERE p.task_id=t.id AND p.operation_id=t.state->'pending'->>'operation_id')
 AND NOT EXISTS(SELECT 1 FROM report_run r JOIN report_job j ON j.report_id=r.id WHERE r.task_id=t.id AND r.operation_id=t.state->'pending'->>'operation_id')) AS missing
 FROM queue"""


def summary(conn: Connection, space: str, minutes: int) -> Doc:
    args = {"w": space, "minutes": minutes}

    def one(sql: str) -> Doc:
        return dict(conn.execute(text(sql), args).mappings().one())

    live = one(LIVE)
    http = one("""SELECT count(*) n,count(*) FILTER(WHERE status>=500) errors,
        count(*) FILTER(WHERE status BETWEEN 400 AND 499) rejected,
        percentile_disc(0.95) WITHIN GROUP (ORDER BY elapsed_ms) p95
        FROM runtime_request WHERE workspace_id=:w AND recorded_at>=now()-make_interval(mins=>:minutes)""")
    chat = one("""SELECT count(*) n,count(*) FILTER(WHERE t.status='failed') failed,
        count(first_ms) samples,percentile_disc(0.95) WITHIN GROUP (ORDER BY first_ms) p95,
        coalesce(sum(tokens),0) tokens,count(tokens) metered
        FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id JOIN chat_user u ON u.id=c.owner_id
        WHERE u.workspace_id=:w AND t.created_at>=now()-make_interval(mins=>:minutes)""")
    timing = one("""WITH events AS (
        SELECT t.id, t.created_at,min(e.emitted_at) FILTER(WHERE e.kind='status' AND e.payload->>'status'='streaming') claimed
        FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id JOIN chat_user u ON u.id=c.owner_id
        JOIN turn_event e ON e.turn_id=t.id AND e.kind='status'
        WHERE u.workspace_id=:w AND t.created_at>=now()-make_interval(mins=>:minutes)
        GROUP BY t.id)
        SELECT percentile_disc(0.95) WITHIN GROUP(ORDER BY (extract(epoch from claimed-created_at)*1000)::bigint) p95 FROM events""")
    chat["queue_p95"] = timing["p95"]
    work = one("""WITH runs AS (
       SELECT j.operation_id,min(j.created_at) started,max(j.finished_at) ended,bool_or(j.status='failed') failed
       FROM planning_job j JOIN planning_task t ON t.id=j.task_id WHERE t.workspace_id=:w
       GROUP BY j.operation_id HAVING bool_and(j.status IN ('succeeded','failed')))
       SELECT count(*) n,count(*) FILTER(WHERE failed) failed,
       percentile_disc(0.95) WITHIN GROUP(ORDER BY (extract(epoch from ended-started)*1000)::bigint) p95
       FROM runs WHERE ended>=now()-make_interval(mins=>:minutes)""")
    tools = one("""SELECT count(*) FILTER(WHERE action IN ('tool.result','tool.blocked')) n,
        count(*) FILTER(WHERE action IN ('tool.result','tool.blocked') AND outcome IN ('failed','denied')) failed,
        count(*) FILTER(WHERE action LIKE 'report.%.failed') report_failed,
        count(*) FILTER(WHERE action LIKE 'report.%.succeeded') report_done
        FROM audit_event WHERE workspace_id=:w AND occurred_at>=now()-make_interval(mins=>:minutes)""")
    recent = conn.execute(
        text("""SELECT trace_id,route,method,resource,status,elapsed_ms,recorded_at,config_version
        FROM runtime_request WHERE workspace_id=:w AND recorded_at>=now()-make_interval(mins=>:minutes)
        ORDER BY recorded_at DESC LIMIT 30"""),
        args,
    ).mappings()
    return {
        "http": http,
        "chat": chat,
        "work": work,
        "live": live,
        "tools": tools,
        "config": runtime(),
        "alerts": alerts(http, chat, live),
        "recent": [dict(r) for r in recent],
    }


@router.get("")
def metrics(request: Request, minutes: int = Query(60, ge=1, le=10080)) -> Doc:
    with engine.begin() as conn:
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        verify_target(conn)
        identify(conn, request)
        return summary(conn, request.state.profile["workspace_id"], minutes)


@router.get("/explorer/view")
def explorer(
    request: Request,
    minutes: int = Query(60, ge=1, le=10080),
    conversation: str = "",
    task: str = "",
    offset: int = Query(0, ge=0),
    q: str = "",
    mode: str = "chat",
) -> Doc:
    from app.timeline import explore

    with engine.begin() as conn:
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        verify_target(conn)
        user = identify(conn, request)
        return explore(
            conn,
            request.state.profile["workspace_id"],
            user,
            minutes,
            conversation,
            task,
            offset,
            q,
            mode,
        )


@router.get("/{ref}")
def trace(request: Request, ref: str) -> Doc:
    with engine.connect() as conn:
        verify_target(conn)
        identify(conn, request)
        if not REF.fullmatch(ref):
            raise HTTPException(422, "请提供追踪编号或业务编号")
        args = {"w": request.state.profile["workspace_id"], "ref": ref}
        req = (
            conn.execute(
                text("""SELECT trace_id,method,route,status,elapsed_ms,resource,config_version,recorded_at
           FROM runtime_request WHERE workspace_id=:w AND trace_id=:ref"""),
                args,
            )
            .mappings()
            .first()
        )
        resource = (req and req["resource"]) or ref
        args["root"] = resource
        rows = (
            conn.execute(
                text("""WITH related AS (
           SELECT trace_id FROM audit_event WHERE workspace_id=:w AND (resource=:root OR trace_id=:root OR details->>'call_id'=:root)
           UNION SELECT :root
           UNION SELECT resource FROM audit_event WHERE workspace_id=:w AND trace_id=:root AND action LIKE 'task.card.%'
           UNION SELECT details->>'task_id' FROM audit_event WHERE workspace_id=:w AND trace_id=:root AND action='report.submit')
           SELECT occurred_at,action,outcome,origin,resource,trace_id,details FROM audit_event
           WHERE workspace_id=:w AND (trace_id=:ref OR trace_id IN (SELECT trace_id FROM related))
           ORDER BY id DESC LIMIT 101"""),
                args,
            )
            .mappings()
            .all()
        )
        tasks = {resource}
        tasks.update(r["trace_id"] for r in rows if r["action"].startswith("task."))
        jobs = (
            conn.execute(
                text("""SELECT j.task_id,j.operation_id,j.strategy,j.attempt,j.status,j.task_revision,
            (extract(epoch from j.finished_at-j.created_at)*1000)::bigint elapsed_ms
            FROM planning_job j JOIN planning_task t ON t.id=j.task_id
            WHERE t.workspace_id=:w AND j.task_id=ANY(:tasks)
            ORDER BY j.task_revision DESC,j.ordinal LIMIT 60"""),
                {"w": args["w"], "tasks": list(tasks)},
            )
            .mappings()
            .all()
        )
        if not req and not rows and not jobs:
            raise HTTPException(404, "未找到追踪记录")
        return {
            "jobs": [dict(j) for j in jobs],
            "request": dict(req) if req else None,
            "events": [dict(r) for r in reversed(rows[:100])],
            "truncated": len(rows) > 100,
        }
