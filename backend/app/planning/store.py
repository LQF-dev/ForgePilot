"""PostgreSQL adapter. A fresh machine is populated for each request, never cached."""

import json
import time
from datetime import UTC, date
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.inputs.service import scope
from app.inputs.versions import current, read_version
from app.scheduling.inputs import freeze
from app.scheduling.validation import Allocation
from app.worker_health import require_worker

from .machine import Machine, Rejected
from .models import Task

Doc = dict[str, Any]


def encode(value: Any) -> str:
    return json.dumps(jsonable_encoder(value), ensure_ascii=False)


class Store:
    def __init__(self, conn: Connection, user: str, *, write: bool = False):
        self.source_turn: UUID | None = None
        self.conn = conn
        self.user = user
        space = conn.scalar(
            text(
                """SELECT w.id FROM workspace w JOIN chat_user u ON u.workspace_id=w.id
            WHERE u.id=:u"""
                + (" FOR UPDATE OF w" if write else "")
            ),
            {"u": user},
        )
        if not space:
            raise HTTPException(404, "用户空间不存在")
        self.space = str(space)
        self.machine = Machine()

    def bind(self, month: str, version: int | None) -> str:
        params = scope(self.conn, self.user, month)
        active = current(self.conn, params)
        if version is not None and version != active:
            raise Rejected("输入已变化，请刷新并选择当前版本")
        tables = read_version(self.conn, params, active)
        # Restore can expose a newer head without loading its rows. We now hold
        # the workspace lock and have fetched that exact version.
        self.machine._current.pop(month, None)
        ref = self.machine.bind(freeze(month, active, tables))
        self.conn.execute(
            text("""INSERT INTO planning_input(workspace_id,id,month,version,snapshot)
            VALUES(:workspace_id,:id,:month,:v,cast(:data as jsonb)) ON CONFLICT DO NOTHING"""),
            {**params, "id": ref, "v": active, "data": encode(tables)},
        )
        return ref

    def load(self, tid: str, revision: int | None = None, *, lock: bool = False) -> Task:
        params = {"t": tid, "u": self.user, "w": self.space}
        row = (
            self.conn.execute(
                text(
                    """SELECT * FROM planning_task WHERE id=:t AND user_id=:u
            AND workspace_id=:w"""
                    + (" FOR UPDATE" if lock else "")
                ),
                params,
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "排程任务不存在")
        if revision is None:
            doc = {k: row[k] for k in Task.model_fields}
            doc["updated_at"] = row["updated_at"].astimezone(UTC)
            labels = row["labels"]
        else:
            saved = self.conn.scalar(
                text("SELECT snapshot FROM planning_history WHERE task_id=:t AND revision=:r"),
                {**params, "r": revision},
            )
            if not saved:
                raise HTTPException(404, "任务历史版本不存在")
            doc, labels = saved["task"], saved["labels"]
        task = Task.model_validate_json(encode(doc))
        s = task.state
        m = self.machine
        m._tasks[tid] = task
        if s.month and s.input_id:
            inp = self.conn.execute(
                text("""SELECT version,snapshot,source_turn FROM planning_input
                WHERE workspace_id=:w AND id=:ref AND month=:month"""),
                {**params, "ref": s.input_id, "month": date.fromisoformat(s.month + "-01")},
            ).first()
            if not inp or s.simulation != s.input_id.startswith("trial-"):
                raise Rejected("原始排程输入缺失，不能自动切换版本")
            frozen = freeze(s.month, inp.version, inp.snapshot)
            if s.simulation:
                m._inputs[s.input_id] = frozen
            elif m.bind(frozen) != s.input_id:
                raise Rejected("输入版本不一致")
            args = scope(self.conn, self.user, s.month)
            m._current[s.month] = f"{s.month}-v{current(self.conn, args)}"
            plan = self.conn.scalar(
                text("""SELECT id FROM production_plan WHERE workspace_id=:workspace_id
                AND month=:month AND current_plan"""),
                args,
            )
            if plan:
                m._plans[s.month] = plan
        if s.candidate_ids:
            rows = self.conn.execute(
                text("""SELECT id,details FROM planning_candidate WHERE task_id=:t
                AND input_id=:ref AND generation=:g AND id=ANY(:ids)"""),
                {"t": tid, "ref": s.input_id, "g": s.generation, "ids": list(s.candidate_ids)},
            )
            for c in rows:
                m._rows[tid, c.id] = tuple(
                    Allocation(date.fromisoformat(r["day"]), r["line"], r["product"], r["quantity"])
                    for r in c.details
                )
                m._labels[tid, c.id] = tuple(labels[c.id])
        return task

    def view(self, t: Task, *, historical: bool = False) -> Doc:
        m = self.machine
        available = {
            cid: jsonable_encoder(m.candidate(t.id, cid))
            for cid in t.state.candidate_ids
            if (t.id, cid) in m._rows
        }
        missing = [cid for cid in t.state.candidate_ids if cid not in available]
        month = t.state.month or ""
        from app.rbac import principal

        grants = principal(self.conn, self.user)["permissions"]
        actions = (
            [] if historical or "tasks.write" not in grants else sorted(m.allowed_actions(t.id))
        )
        token = None
        if "confirm" in actions:
            token = self.conn.scalar(
                text(
                    "SELECT review_token FROM planning_task WHERE id=:t AND revision=:r AND review_until>clock_timestamp()"
                ),
                {"t": t.id, "r": t.revision},
            )
            if not token:
                actions.remove("confirm")
        trial_draft = None
        if t.state.simulation and not historical:
            from app.inputs.drafts import card

            source = self.conn.scalar(
                text("SELECT source_turn FROM planning_input WHERE workspace_id=:w AND id=:id"),
                {"w": self.space, "id": t.state.input_id},
            )
            if source and (draft := card(self.conn, source)):
                trial_draft = {**draft, "turn_id": str(source)}
        return {
            "trial_draft": trial_draft,
            "review_token": str(token) if token else None,
            **t.model_dump(mode="json"),
            "last_seq": t.revision,
            "allowed_actions": actions,
            "current_input_id": m._current.get(month),
            "current_plan_id": m._plans.get(month),
            "candidates": available,
            "missing_candidates": missing,
            "historical": historical,
        }

    def save(
        self,
        t: Task,
        action: str,
        *,
        actor: str,
        conversation: UUID | None = None,
        parent_revision: int | None = None,
    ) -> Doc:
        """Caller owns the transaction and workspace lock. Every mutation below commits together."""
        started_ms = time.time_ns() // 1_000_000
        m = self.machine
        labels = {
            cid: m._labels[t.id, cid] for cid in t.state.candidate_ids if (t.id, cid) in m._labels
        }
        params = {
            "w": self.space,
            "u": self.user,
            "t": t.id,
            "r": t.revision,
            "stage": t.stage.value,
            "status": t.status.value,
            "state": t.state.model_dump_json(),
            "labels": encode(labels),
            "at": t.updated_at,
            "parent": t.parent_id,
            "pr": parent_revision,
        }
        if t.revision == 1:
            self.conn.execute(
                text("""INSERT INTO planning_task
                (id,user_id,workspace_id,parent_id,parent_revision,stage,status,state,labels,revision,last_seq,updated_at)
                VALUES(:t,:u,:w,:parent,:pr,:stage,:status,cast(:state as jsonb),cast(:labels as jsonb),:r,:r,:at)"""),
                params,
            )
        else:
            updated = self.conn.execute(
                text("""UPDATE planning_task SET review_token=NULL,review_until=NULL,stage=:stage,status=:status,
                state=cast(:state as jsonb),labels=cast(:labels as jsonb),revision=:r,last_seq=:r,updated_at=:at
                WHERE workspace_id=:w AND user_id=:u AND id=:t AND revision=:prev"""),
                {**params, "prev": t.revision - 1},
            )
            if updated.rowcount != 1:
                raise Rejected("任务版本已变化")
        if action == "select":
            self.conn.execute(
                text("""UPDATE planning_task SET review_token=gen_random_uuid(),
                review_until=clock_timestamp()+interval '15 minutes' WHERE id=:t"""),
                params,
            )
        if conversation:
            self.conn.execute(
                text(
                    """INSERT INTO planning_conversation VALUES(:t,:cid,:u) ON CONFLICT DO NOTHING"""
                ),
                {**params, "cid": conversation},
            )
        if action == "generation_ready":
            for cid in labels:
                self.conn.execute(
                    text("""INSERT INTO planning_candidate(task_id,id,input_id,generation,details)
                    VALUES(:t,:cid,:ref,:g,cast(:rows as jsonb)) ON CONFLICT DO NOTHING"""),
                    {
                        **params,
                        "cid": cid,
                        "ref": t.state.input_id,
                        "g": t.state.generation,
                        "rows": encode(m._rows[t.id, cid]),
                    },
                )
        if action == "confirm":
            month = date.fromisoformat(str(t.state.month) + "-01")
            previous = self.conn.scalar(
                text("""UPDATE production_plan SET current_plan=false
                WHERE workspace_id=:w AND month=:month AND current_plan RETURNING version"""),
                {**params, "month": month},
            )
            self.conn.execute(
                text("""INSERT INTO production_plan
                (id,task_id,workspace_id,month,version,candidate_id,current_plan)
                VALUES(:id,:t,:w,:month,:v,:cid,true)"""),
                {
                    **params,
                    "month": month,
                    "v": (previous or 0) + 1,
                    "cid": t.state.selected_candidate_id,
                    "id": t.state.plan_id,
                },
            )
        self.conn.execute(
            text("""INSERT INTO planning_history(task_id,revision,snapshot,action,actor)
            VALUES(:t,:r,cast(:doc as jsonb),:a,:actor)"""),
            {
                **params,
                "doc": encode(
                    {
                        "task": t.model_dump(mode="json"),
                        "labels": labels,
                        "conversation": str(conversation) if conversation else None,
                        "saved_from": started_ms,
                        "saved_to": time.time_ns() // 1_000_000,
                        "turn": str(self.source_turn) if self.source_turn else None,
                    }
                ),
                "a": action,
                "actor": actor,
            },
        )
        self.conn.execute(
            text("""UPDATE planning_outbox SET consumed_at=now()
            WHERE task_id=:t AND operation_id IS NOT NULL AND consumed_at IS NULL"""),
            params,
        )
        op = t.state.pending
        self.conn.execute(
            text("""INSERT INTO planning_outbox(task_id,seq,kind,operation_id,payload)
            VALUES(:t,:r,:a,:op,cast(:payload as jsonb))"""),
            {
                **params,
                "a": action,
                "op": op.operation_id if op else None,
                "payload": encode({"stage": t.stage, "status": t.status, "pending": op}),
            },
        )
        if op and op.kind != "export":
            require_worker(self.conn)
            names = (op.strategy,) if op.strategy else t.state.strategies
            from .remote import endpoint

            url = endpoint()
            if url and self.conn.scalar(
                text("""SELECT 1 FROM planning_job j JOIN planning_task p ON p.id=j.task_id
                WHERE p.workspace_id=:w AND p.state->>'input_id'=:input AND j.strategy=ANY(:names)
                AND j.remote_url IS NOT NULL AND (j.status IN ('queued','running','retry','unknown') OR j.check_after IS NOT NULL)
                LIMIT 1"""),
                {"w": self.space, "input": t.state.input_id, "names": list(names)},
            ):
                raise Rejected("相同输入和策略已有外部作业，核查完成前不能重复下发")
            self.conn.execute(
                text("""INSERT INTO planning_job
                (operation_id,strategy,ordinal,task_id,task_revision,generation,remote_url)
                VALUES(:op,:name,:n,:t,:r,:g,:url)"""),
                [
                    {
                        "op": op.operation_id,
                        "name": name,
                        "url": url,
                        "n": n,
                        "t": t.id,
                        "r": t.revision,
                        "g": op.generation,
                    }
                    for n, name in enumerate(names, 1)
                ],
            )
        elif not op:
            self.conn.execute(
                text("""UPDATE planning_job SET status='cancelled',
                lease_token=NULL,lease_until=NULL,finished_at=now()
                WHERE task_id=:t AND status IN ('queued','retry','running','unknown')"""),
                params,
            )
        return self.view(t)
