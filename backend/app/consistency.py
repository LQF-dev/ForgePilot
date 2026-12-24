"""Read-only recovery gates. Never repair missing business evidence by guessing."""

import hashlib
import io
import json
from typing import Any
from zipfile import ZipFile

from fastapi.encoders import jsonable_encoder
from sqlalchemy.engine import Connection

from app.inputs.service import snapshot
from app.planning.models import Task
from app.planning.store import Store, encode
from app.reports.models import CandidateRef, PlanRef, PreviewRequest, Reference
from app.reports.sources import build, read_section

Doc = dict[str, Any]


def ensure(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


CHECKS = {
    "INPUT_SEQUENCE": """SELECT 1 FROM input_version GROUP BY workspace_id,month HAVING min(version)<>1 OR max(version)<>count(*)""",
    "HISTORY_INPUT": """SELECT 1 FROM planning_history h JOIN planning_task t ON t.id=h.task_id
 LEFT JOIN planning_input i ON i.workspace_id=t.workspace_id AND i.id=h.snapshot#>>'{task,state,input_id}'
 WHERE h.snapshot#>>'{task,state,input_id}' IS NOT NULL AND (i.id IS NULL OR to_char(i.month,'YYYY-MM') IS DISTINCT FROM h.snapshot#>>'{task,state,month}')""",
    "HISTORY_CANDIDATE": """SELECT 1 FROM planning_history h CROSS JOIN LATERAL jsonb_array_elements_text(h.snapshot#>'{task,state,candidate_ids}') x(id)
 WHERE NOT EXISTS(SELECT FROM planning_candidate c WHERE c.task_id=h.task_id AND c.id=x.id AND c.input_id=h.snapshot#>>'{task,state,input_id}' AND c.generation=(h.snapshot#>>'{task,state,generation}')::int)""",
    "DRAFT_VERSION": """SELECT 1 FROM input_draft d WHERE d.status='applied' AND NOT EXISTS
 (SELECT FROM input_version v WHERE v.workspace_id=d.workspace_id AND v.month=d.month AND v.version=d.applied_version AND v.draft_id=d.id AND v.version=d.base_version+1)""",
    "MONTH_POINTER": """SELECT 1 FROM production_plan GROUP BY workspace_id,month HAVING count(*) FILTER(WHERE current_plan)<>1 OR max(version) FILTER(WHERE current_plan)<>max(version) OR min(version)<>1 OR count(*)<>max(version)""",
    "TASK_HISTORY": """SELECT 1 FROM planning_task t LEFT JOIN planning_history h ON h.task_id=t.id AND h.revision=t.revision
 WHERE h.task_id IS NULL OR t.last_seq<>t.revision OR t.state IS DISTINCT FROM h.snapshot#>'{task,state}'
 OR t.labels IS DISTINCT FROM h.snapshot->'labels' OR t.stage IS DISTINCT FROM h.snapshot#>>'{task,stage}'
 OR t.status IS DISTINCT FROM h.snapshot#>>'{task,status}' OR t.revision<>(SELECT count(*) FROM planning_history WHERE task_id=t.id)
 OR EXISTS (SELECT 1 FROM planning_history x WHERE x.task_id=t.id AND (x.revision<1 OR x.revision>t.revision))""",
    "PLAN_LINK": """SELECT 1 FROM planning_task t LEFT JOIN production_plan p ON p.task_id=t.id
 WHERE (t.state->>'plan_id') IS DISTINCT FROM p.id OR (p.id IS NOT NULL AND (p.candidate_id IS DISTINCT FROM t.state->>'selected_candidate_id' OR to_char(p.month,'YYYY-MM') IS DISTINCT FROM t.state->>'month'))""",
    "REPORT_LINK": """SELECT 1 FROM planning_task t WHERE t.stage='report_exported' AND NOT EXISTS
 (SELECT FROM report_run r WHERE r.task_id=t.id AND r.id=t.state->>'report_id' AND NOT EXISTS
 (SELECT FROM report_job j WHERE j.report_id=r.id AND j.status<>'succeeded'))""",
    "REPORT_OWNER": """SELECT 1 FROM report_run r WHERE r.task_id IS DISTINCT FROM r.snapshot#>>'{target,source,task_id}'""",
    "REPORT_STEPS": """SELECT 1 FROM report_run r LEFT JOIN report_job j ON j.report_id=r.id GROUP BY r.id
 HAVING count(j.step)<2 OR count(*) FILTER(WHERE j.step='analysis')<>1""",
    "PENDING_OUTBOX": """SELECT 1 FROM planning_task t WHERE t.status='running' AND NOT EXISTS
 (SELECT FROM planning_outbox e WHERE e.task_id=t.id AND e.seq=t.revision AND e.operation_id=t.state#>>'{pending,operation_id}' AND e.consumed_at IS NULL)""",
    "PENDING_REPORT": """SELECT 1 FROM planning_task t WHERE t.state#>>'{pending,kind}'='export' AND NOT EXISTS
 (SELECT FROM report_run r WHERE r.task_id=t.id AND r.task_revision=t.revision AND r.operation_id=t.state#>>'{pending,operation_id}')""",
    "PENDING_STRATEGIES": """SELECT 1 FROM planning_task t WHERE t.status='running' AND t.state#>>'{pending,kind}'<>'export'
 AND (SELECT jsonb_agg(j.strategy ORDER BY j.ordinal) FROM planning_job j WHERE j.task_id=t.id AND j.task_revision=t.revision
 AND j.operation_id=t.state#>>'{pending,operation_id}' AND j.generation=(t.state#>>'{pending,generation}')::int AND j.status<>'cancelled')
 IS DISTINCT FROM CASE WHEN t.state#>>'{pending,strategy}' IS NOT NULL THEN jsonb_build_array(t.state#>>'{pending,strategy}') ELSE t.state->'strategies' END""",
    "STRAY_JOB": """SELECT 1 FROM planning_job j JOIN planning_task t ON t.id=j.task_id WHERE j.status IN ('queued','running','retry','unknown') AND
 (j.task_revision<>t.revision OR j.operation_id IS DISTINCT FROM t.state#>>'{pending,operation_id}')""",
    "REMOTE_CHECK": """SELECT 1 FROM planning_job WHERE check_after IS NOT NULL AND (remote_key IS NULL OR remote_url IS NULL OR status NOT IN ('unknown','cancelled'))""",
    "JOB_RECEIPT": """SELECT 1 FROM planning_outbox e JOIN planning_task t ON t.id=e.task_id
 WHERE e.operation_id IS NOT NULL AND e.consumed_at IS NULL AND (e.seq<>t.revision OR e.operation_id IS DISTINCT FROM t.state#>>'{pending,operation_id}')""",
    "TURN_SEQUENCE": """SELECT 1 FROM chat_turn t LEFT JOIN turn_event e ON t.id=e.turn_id GROUP BY t.id HAVING count(e.seq)<>t.seq OR coalesce(max(e.seq),0)<>t.seq""",
    "WORKSPACE_OWNER": """SELECT 1 FROM workspace w WHERE EXISTS(SELECT FROM chat_user WHERE workspace_id=w.id)
 AND NOT EXISTS(SELECT FROM chat_user WHERE workspace_id=w.id AND enabled AND 'admin'=ANY(roles))""",
}


def reference(section: Doc) -> Reference:
    s = section["source"]
    if s["plan_id"]:
        return PlanRef(plan_id=s["plan_id"])
    return CandidateRef(
        task_id=s["task_id"], revision=s["revision"], candidate_id=s["candidate_id"]
    )


def validate_file(fmt: str, content: bytes) -> None:
    if fmt == "pdf":
        ensure(content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF"), "PDF_FORMAT")
    else:
        with ZipFile(io.BytesIO(content)) as book:
            ensure(
                {"xl/workbook.xml", "[Content_Types].xml"}.issubset(book.namelist())
                and book.testzip() is None,
                "XLSX_FORMAT",
            )


def inspect_data(conn: Connection) -> Doc:
    for name, sql in CHECKS.items():
        ensure(conn.exec_driver_sql(sql + " LIMIT 1").first() is None, name)
    for v in conn.exec_driver_sql("""SELECT DISTINCT ON (workspace_id,month) * FROM input_version
        ORDER BY workspace_id,month,version DESC"""):
        live = jsonable_encoder(snapshot(conn, {"workspace_id": v.workspace_id, "month": v.month}))
        for kind, rows in live.items():

            def normalized(items: list[Doc]) -> list[Doc]:
                return [{k: x for k, x in row.items() if k != "updated_at"} for row in items]

            ensure(normalized(rows) == normalized(v.snapshot[kind]), "INPUT_HEAD")
    for h in conn.exec_driver_sql("SELECT task_id,revision,snapshot FROM planning_history"):
        task = Task.model_validate_json(encode(h.snapshot["task"]))
        ensure(task.id == h.task_id and task.revision == h.revision, "HISTORY_ID")
    for t in conn.exec_driver_sql("SELECT id,user_id FROM planning_task"):
        store = Store(conn, str(t.user_id))
        current = store.load(t.id)
        for cid in current.state.candidate_ids:
            read_section(
                store, CandidateRef(task_id=t.id, revision=current.revision, candidate_id=cid)
            )
        if current.state.plan_id:
            read_section(store, PlanRef(plan_id=current.state.plan_id))
    for r in conn.exec_driver_sql(
        "SELECT r.snapshot,t.user_id FROM report_run r JOIN planning_task t ON t.id=r.task_id"
    ):
        saved = r.snapshot
        request = PreviewRequest(
            target=reference(saved["target"]),
            baseline=reference(saved["baseline"]) if saved["baseline"] else None,
        )
        rebuilt = json.loads(encode(build(Store(conn, str(r.user_id)), request)))
        rebuilt["generated_at"] = saved["generated_at"]
        ensure(rebuilt == saved, "REPORT_SNAPSHOT")
    files = {}
    for f in conn.exec_driver_sql(
        "SELECT report_id,step,content FROM report_job WHERE content IS NOT NULL ORDER BY report_id,step"
    ):
        data = bytes(f.content)
        validate_file(f.step, data)
        files[f.report_id + "." + f.step] = hashlib.sha256(data).hexdigest()
    pending = {
        name: conn.exec_driver_sql(sql).scalar_one()
        for name, sql in {
            "chat": "SELECT count(*) FROM chat_turn WHERE status IN ('queued','streaming')",
            "tasks": "SELECT count(*) FROM planning_task WHERE status='running'",
            "strategies": "SELECT count(*) FROM planning_job WHERE status IN ('queued','running','retry','unknown')",
            "reports": "SELECT count(*) FROM report_job WHERE status IN ('queued','running','retry')",
            "external": "SELECT count(*) FROM planning_job WHERE check_after IS NOT NULL OR (remote_url IS NOT NULL AND status IN ('queued','running','retry'))",
        }.items()
    }
    return {"files": files, "pending": pending, "checks": len(CHECKS)}
