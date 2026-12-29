"""Read one consistent, workspace-scoped timeline. Never expose raw prompts of other users."""

from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection

Doc = dict[str, Any]


def ms(value: datetime | None) -> int | None:
    return int(value.timestamp() * 1000) if value else None


def explore(
    conn: Connection,
    space: str,
    user: str,
    minutes: int,
    cid: str,
    task: str,
    offset: int,
    q: str,
    mode: str,
) -> Doc:
    params: Doc = {
        "w": space,
        "u": user,
        "c": cid,
        "t": task,
        "m": minutes,
        "skip": offset,
        "q": "%" + q.strip()[:100] + "%",
    }

    def rows(sql: str) -> list[Doc]:
        return [dict(r) for r in conn.execute(text(sql), params).mappings()]

    if not (cid or task):
        if mode == "models":
            sql = """SELECT a.id,a.resource,a.details,a.outcome,a.occurred_at AS activity,u.username
            FROM audit_event a JOIN chat_user u ON u.id=a.actor_id AND u.workspace_id=a.workspace_id
            WHERE a.workspace_id=:w AND a.action='model.call'
            AND (a.resource ILIKE :q OR u.username ILIKE :q OR a.details->>'model' ILIKE :q)"""
        elif mode == "plans":
            sql = """SELECT t.id,t.stage,t.status,t.revision,t.updated_at AS activity,u.username,
            t.state->>'month' AS month,t.state->>'generation' AS generation
            FROM planning_task t JOIN chat_user u ON u.id=t.user_id
            WHERE t.workspace_id=:w AND (t.id ILIKE :q OR u.username ILIKE :q OR t.state->>'month' ILIKE :q)"""
        else:
            sql = """SELECT c.id,u.username,CASE WHEN c.owner_id=:u THEN c.title ELSE '成员会话 · '||left(c.id::text,8) END title,
            greatest(c.updated_at,max(t.updated_at),linked.activity) activity,
            count(t.id) n,count(*) FILTER(WHERE t.status='failed') failed,sum(t.tokens) tokens,
            coalesce(sum(extract(epoch from t.updated_at-t.created_at)*1000),0)::bigint chat_ms,linked.tasks
            FROM conversation c JOIN chat_user u ON u.id=c.owner_id
            LEFT JOIN chat_turn t ON t.conversation_id=c.id
            LEFT JOIN LATERAL (SELECT max(p.updated_at) activity,count(*) tasks FROM planning_conversation pc
             JOIN planning_task p ON p.id=pc.task_id WHERE pc.conversation_id=c.id AND p.workspace_id=:w) linked ON TRUE
            WHERE u.workspace_id=:w AND (u.username ILIKE :q OR c.id::text ILIKE :q OR (c.owner_id=:u AND c.title ILIKE :q)
             OR EXISTS(SELECT FROM planning_conversation pc WHERE pc.conversation_id=c.id AND pc.task_id ILIKE :q))
            GROUP BY c.id,u.username,linked.activity,linked.tasks"""
        listing = rows(
            "SELECT * FROM ("
            + sql
            + ") listed WHERE activity>=now()-make_interval(mins=>:m) ORDER BY activity DESC,id LIMIT 31 OFFSET :skip"
        )
        return {"items": listing[:30], "more": len(listing) > 30}
    turns: list[Doc] = []
    if cid:
        if not rows(
            """SELECT c.id FROM conversation c JOIN chat_user u ON u.id=c.owner_id WHERE u.workspace_id=:w AND c.id::text=:c"""
        ):
            raise HTTPException(404, "会话不存在")
        turns = rows("""SELECT t.id::text id, t.status,t.created_at,t.updated_at,t.first_ms,t.tokens,t.provider,t.model,
          CASE WHEN c.owner_id=:u THEN t.question END question,CASE WHEN c.owner_id=:u THEN t.answer END answer,
          t.schedule->>'task_id' task,t.schedule->>'action' proposal,t.report->>'rid' rid,t.report->>'action' report,
          t.schedule_ref->>'id' ref,t.page_context->>'kind' page
          FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id WHERE c.id::text=:c ORDER BY t.created_at,t.id""")
    tasks = rows("""SELECT t.id,t.status,t.revision,t.stage,t.created_at,t.state->>'month' AS month,t.state->>'plan_id' AS plan
        FROM planning_task t WHERE t.workspace_id=:w AND (CASE WHEN :c='' THEN t.id=:t ELSE EXISTS(
        SELECT FROM planning_conversation pc WHERE pc.task_id=t.id AND pc.conversation_id::text=:c) END) ORDER BY t.created_at""")
    if not cid and not tasks:
        raise HTTPException(404, "任务不存在")
    params["tasks"] = [t["id"] for t in tasks]
    params["turns"] = [t["id"] for t in turns]
    reports = rows("""SELECT r.id,r.task_id,r.task_revision,r.created_at,r.provider,r.snapshot->>'kind' kind,
      r.snapshot#>>'{target,indicators,summary,produced}' produced,r.snapshot#>>'{target,indicators,summary,shortage}' shortage
      FROM report_run r JOIN planning_task p ON p.id=r.task_id WHERE p.workspace_id=:w AND
      (r.task_id=ANY(:tasks) OR EXISTS(SELECT FROM audit_event a WHERE a.workspace_id=:w AND a.resource=r.id AND a.action='report.submit' AND a.trace_id=ANY(:turns)))""")
    params["reports"] = [r["id"] for r in reports]
    params["refs"] = params["tasks"] + params["turns"] + params["reports"]
    audit = rows("""SELECT id,occurred_at,trace_id,resource,action,outcome,details FROM audit_event
       WHERE workspace_id=:w AND trace_id=ANY(:refs) ORDER BY id""")
    now = int(datetime.now(UTC).timestamp() * 1000)
    nodes: dict[str, Doc] = {}

    def add(
        key: str,
        parent: str,
        name: str,
        start: int | None,
        end: int | None,
        status: str = "success",
        kind: str = "event",
        **info: Any,
    ) -> str:
        nodes[key] = {
            "id": key,
            "parent": parent,
            "name": name,
            "start": start,
            "end": end,
            "status": status,
            "kind": kind,
            "info": {k: v for k, v in info.items() if v is not None},
        }
        return key

    def point(key: str, parent: str, name: str, at: Any, **info: Any) -> str:
        return add(key, parent, name, ms(at), ms(at), **info)

    # Events record the actual claim, first response and completion instants.
    events = rows("""SELECT turn_id::text tid,seq,kind,emitted_at,payload-'text' AS data
      FROM turn_event WHERE turn_id::text=ANY(:turns) AND kind IN ('status','tool.start','tool.result','page.action','turn.done')
      ORDER BY turn_id,seq""")
    for i, t in enumerate(turns, 1):
        tid = t["id"]
        start = ms(t["created_at"])
        end = ms(t["updated_at"]) if t["status"] not in ("queued", "streaming") else None
        group = [e for e in events if e["tid"] == tid]
        claimed = next(
            (
                ms(e["emitted_at"])
                for e in group
                if e["kind"] == "status" and e["data"].get("status") == "streaming"
            ),
            None,
        )
        done = next((ms(e["emitted_at"]) for e in group if e["kind"] == "turn.done"), None) or end
        add(
            tid,
            "",
            f"{i:02} · " + (t["question"] or "成员对话"),
            start,
            done,
            t["status"],
            "turn",
            **{
                k: v
                for k, v in t.items()
                if k not in ("id", "status", "created_at", "updated_at", "question")
            },
        )
        if claimed or not done:
            add(
                tid + "/q",
                tid,
                "等待 Worker",
                start,
                claimed,
                "success" if claimed else "queued",
                "queue",
                source="generation.claim",
            )
        if claimed:
            add(
                tid + "/w",
                tid,
                "处理消息至结束",
                claimed,
                done,
                t["status"],
                "worker",
                source="generation.run_one",
            )
        if t["first_ms"] is not None and start:
            add(
                tid + "/first",
                tid,
                "首字到达",
                start + t["first_ms"],
                start + t["first_ms"],
                first_ms=t["first_ms"],
            )
        calls: dict[str, Doc] = {}
        for e in group:
            payload = e["data"] or {}
            call = str(payload.get("id", e["seq"]))
            key = tid + "/" + call
            if e["kind"] == "tool.start":
                calls[call] = payload
                add(
                    key,
                    tid + "/w" if claimed else tid,
                    payload.get("name", "工具"),
                    ms(e["emitted_at"]),
                    None,
                    "running",
                    "tool",
                    fields=list(payload.get("args", {})),
                )
            if e["kind"] == "page.action":
                add(
                    key + "/page", key, "等待页面回执", ms(e["emitted_at"]), None, "running", "wait"
                )
            if e["kind"] == "tool.result":
                result = payload.get("result") or {}
                status = (
                    "failed"
                    if result.get("error") or result.get("outcome", "ok") != "ok"
                    else "success"
                )
                a, b = payload.get("timing_ms") or (
                    nodes.get(key, {}).get("start"),
                    ms(e["emitted_at"]),
                )
                previous = calls.get(call, {})
                add(
                    key,
                    tid + "/w" if claimed else tid,
                    previous.get("name") or payload.get("name") or "工具结果",
                    a,
                    b,
                    status,
                    "tool",
                    batch_ms=payload.get("batch_ms"),
                    matched=result.get("matched"),
                    count=result.get("count"),
                    fields=list(previous.get("args", {})),
                    outcome=result.get("outcome"),
                )
                if key + "/page" in nodes:
                    nodes[key + "/page"].update(end=b, status=status)
        for key in calls:
            if done and nodes[tid + "/" + key]["end"] is None:
                nodes[tid + "/" + key].update(end=done, status="interrupted")
                page_id = tid + "/" + key + "/page"
                if page_id in nodes:
                    nodes[page_id].update(end=done, status="interrupted")
    for taskrow in tasks:
        point(
            taskrow["id"],
            "",
            "排程任务 · " + (taskrow["month"] or "待选月份"),
            taskrow["created_at"],
            kind="task",
            **{k: v for k, v in taskrow.items() if k not in ("id", "created_at")},
        )
    cards = {
        (a["resource"], a["details"].get("revision")): a["trace_id"]
        for a in audit
        if a["action"].startswith("task.card.") and a["action"] != "task.card.discard"
    }
    report_parents = {a["resource"]: a["trace_id"] for a in audit if a["action"] == "report.submit"}
    history = rows("""SELECT task_id,revision,created_at,action,actor,snapshot->>'turn' turn_id,snapshot->>'conversation' cid,
        snapshot->>'saved_from' saved_from, snapshot->>'saved_to' saved_to,
        snapshot#>'{task,state}' state,snapshot#>>'{task,status}' status FROM planning_history WHERE task_id=ANY(:tasks) ORDER BY task_id,revision""")
    names = {
        "start": "创建任务",
        "generate": "发起计算",
        "regenerate": "重新计算",
        "adjust_input": "调整输入",
        "generation_ready": "归并候选",
        "select": "选择方案",
        "confirm": "确认正式计划",
        "export": "提交报告",
        "report_ready": "报告就绪",
        "retry_export": "重试报告",
        "retry_strategy": "补算策略",
        "operation_failed": "计算失败",
        "export_failed": "导出失败",
        "fork": "创建分支",
        "cancel": "取消任务",
        "finish": "结束任务",
        "update_input": "更新输入",
    }
    previous_op: dict[str, str] = {}
    last: dict[str, int] = {}
    parents: dict[tuple[str, int], str] = {}
    for h in history:
        task_id = h["task_id"]
        rev = h["revision"]
        state = h["state"]
        act = h["action"]
        dt = int(h["saved_from"] or ms(h["created_at"]) or now)
        until = max(dt, int(h["saved_to"] or dt))
        op = state.get("pending") or {}
        parent = h["turn_id"] or cards.get((task_id, rev))
        if not parent and act in ("start", "adjust_input", "update_input"):
            parent = cards.get((task_id, rev + 1))
        if parent not in nodes:
            parent = task_id
        if h["actor"] == "worker" and task_id in previous_op:
            parent = previous_op[task_id]
        key = f"{task_id}/r{rev}"
        parents[task_id, rev] = key
        if h["actor"] != "worker":
            waiting = last.get(task_id) or nodes[parent]["end"]
            if waiting and dt > waiting:
                add(
                    key + "/wait",
                    parent,
                    "两次操作间隔 · 含人工等待",
                    waiting,
                    dt,
                    "waiting",
                    "wait",
                )
        last[task_id] = until
        add(
            key,
            parent,
            f"r{rev} · " + names.get(act, str(act)),
            dt,
            until,
            h["status"],
            "action",
            saved_ms=until - dt if h["saved_to"] else None,
            task=task_id,
            action=act,
            conversation=h["cid"],
            generation=state.get("generation"),
            input_id=state.get("input_id"),
            simulation=state.get("simulation"),
            candidate_ids=state.get("candidate_ids"),
            plan_id=state.get("plan_id"),
            operation=op.get("operation_id"),
            error=state.get("last_error"),
        )
        if op:
            previous_op[task_id] = key
    jobs = rows("""SELECT task_id,task_revision,operation_id,strategy,generation,owner,status,attempt,error,created_at,started_at,finished_at,remote_state,check_count
      FROM planning_job WHERE task_id=ANY(:tasks) ORDER BY task_revision,ordinal""")
    for j in jobs:
        opid = j["operation_id"]
        label = j["strategy"]
        key = opid + "/" + label
        begin = ms(j["created_at"])
        finish = ms(j["finished_at"])
        if opid not in nodes:
            add(
                opid,
                parents[j["task_id"], j["task_revision"]],
                f"第 {j['generation']} 轮 · 策略并行",
                begin,
                finish,
                j["status"],
                "operation",
                task=j["task_id"],
            )
        node = nodes[opid]
        node["start"] = min(node["start"], begin)
        if not finish or not node["end"]:
            node.update(end=None, status="running")
        else:
            node["end"] = max(node["end"], finish)
            if j["status"] == "failed":
                node["status"] = "failed"
        add(
            key,
            opid,
            {
                "demand_first": "需求优先",
                "priority_first": "优先级优先",
                "balanced": "均衡生产",
            }.get(label, str(label)),
            begin,
            finish,
            j["status"],
            "strategy",
            **{k: v for k, v in j.items() if k != "status"},
        )
        attempts = [
            a
            for a in audit
            if a["resource"] == opid
            and a["action"] == "strategy.attempt"
            and a["details"]["strategy"] == label
        ]
        prev = begin
        for attempt in attempts:
            d = attempt["details"]
            n = str(d["attempt"])
            claimed_at = d.get("started_ms")
            if claimed_at:
                add(
                    key + "/q" + n,
                    key,
                    "等待重试" if prev != begin else "等待领取",
                    prev,
                    claimed_at,
                    kind="queue",
                )
            prev = ms(attempt["occurred_at"])
            add(
                key + "/a" + n,
                key,
                "执行尝试 " + n,
                claimed_at,
                prev,
                attempt["outcome"],
                "attempt",
                details=d,
            )
        if not attempts or attempts[-1]["details"]["attempt"] != j["attempt"]:
            claimed_at = ms(j["started_at"])
            if claimed_at:
                add(
                    key + "/a",
                    key,
                    "执行尝试 " + str(j["attempt"]),
                    claimed_at,
                    finish,
                    j["status"],
                    "attempt",
                )
                add(key + "/q", key, "等待领取", prev, claimed_at, kind="queue")
        elif j["status"] == "retry":
            add(key + "/retry", key, "等待重试", prev, None, "retry", "queue")
    for r in reports:
        rid = r["id"]
        parent = report_parents.get(rid) or parents.get((r["task_id"], r["task_revision"]), "")
        add(
            rid,
            parent if parent in nodes else "",
            "报告生成 · " + r["provider"],
            ms(r["created_at"]),
            None,
            "running",
            "report",
            details=r,
        )
    steps = rows("""SELECT report_id,step,status,total_attempts,error,started_at,finished_at,analysis->>'mode' AS mode,
        analysis->>'fallback_reason' reason,octet_length(content) bytes FROM report_job WHERE report_id=ANY(:reports)""")
    for r in reports:
        rid = r["id"]
        subset = [step for step in steps if step["report_id"] == rid]
        if subset and all(x["finished_at"] for x in subset):
            nodes[rid].update(
                end=max(ms(x["finished_at"]) or 0 for x in subset),
                status="failed" if any(x["status"] == "failed" for x in subset) else "success",
            )
        for step in subset:
            part = step["step"]
            key = rid + "/" + part
            add(
                key,
                rid,
                {"analysis": "分析摘要", "xlsx": "Excel 渲染", "pdf": "PDF 渲染"}[part],
                ms(step["started_at"]),
                ms(step["finished_at"]),
                step["status"],
                "step",
                details=step,
            )
            started = None
            for a in audit:
                if a["resource"] != rid or not a["action"].startswith("report." + part + "."):
                    continue
                if a["action"].endswith(".running"):
                    started = ms(a["occurred_at"])
                elif started and not a["action"].endswith(".queued"):
                    add(
                        "attempt" + str(a["id"]),
                        key,
                        "执行尝试 " + str(a["details"]["attempt"]),
                        started,
                        ms(a["occurred_at"]),
                        a["outcome"],
                        "attempt",
                    )
                    started = None
    for a in audit:
        ref = a["trace_id"]
        d = a["details"]
        if a["action"] in ("task.worker_resumed", "report.worker_resumed"):
            point(
                "event" + str(a["id"]),
                ref,
                f"后台心跳恢复（间隔 {d['elapsed_ms'] // 1000} 秒）",
                a["occurred_at"],
                status="success",
                details=d,
                resource=a["resource"],
            )
        elif a["action"] == "model.call":
            start = d["started_ms"]
            parent = (
                ref + "/analysis"
                if ref + "/analysis" in nodes
                else (ref + "/w" if ref + "/w" in nodes else ref)
            )
            add(
                "model" + str(a["id"]),
                parent,
                d["kind"] + " · " + d["model"],
                start,
                start + d["elapsed_ms"],
                a["outcome"],
                "model",
                details=d,
            )
        elif a["action"].startswith(
            ("draft.", "task.remote.", "input.apply", "tool.blocked", "task.card.")
        ):
            point(
                "event" + str(a["id"]),
                ref,
                a["action"],
                a["occurred_at"],
                status=a["outcome"],
                details=d,
                resource=a["resource"],
            )
    for req in rows("""SELECT trace_id,resource,method,route,status,recorded_at,elapsed_ms FROM runtime_request
        WHERE workspace_id=:w AND resource=ANY(:refs) ORDER BY recorded_at"""):
        end = ms(req["recorded_at"]) or now
        add(
            req["trace_id"],
            req["resource"],
            req["method"] + " " + req["route"],
            end - req["elapsed_ms"],
            end,
            "failed" if req["status"] >= 400 else "success",
            "http",
            code=req["status"],
        )
    return {"nodes": sorted(nodes.values(), key=lambda x: x["start"] or now), "now": now}
