"""Execute a persisted proposal under one workspace lock. No path to formal confirmation."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.inputs.drafts import apply_changes, card
from app.inputs.service import scope
from app.inputs.versions import current, read_version
from app.scheduling.inputs import freeze

from .machine import Command, Rejected
from .models import Task
from .service import Decision, resume, session
from .store import Doc, Store, encode


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["run", "trial", "apply", "discard"]
    expected_revision: int = Field(ge=0, le=9223372036854775807)


def bind_trial(store: Store, month: str, version: int, draft: Doc | None, tid: UUID) -> str:
    params = scope(store.conn, store.user, month)
    tables = read_version(store.conn, params, version)
    for change in (draft or {}).get("changes", []):
        item = next((r for r in tables[change["kind"]] if str(r["id"]) == change["row_id"]), None)
        if not item or item["revision"] != change["revision"]:
            raise Rejected("草稿引用的记录已变化，请重新生成。")
        item.update(change["after"])
    ref = store.machine.bind(freeze(month, version, tables), simulation=True)
    store.conn.execute(
        text("""INSERT INTO planning_input(workspace_id,id,month,version,snapshot,source_turn)
        VALUES(:workspace_id,:ref,:month,:v,cast(:snapshot as jsonb),:source)"""),
        {
            **params,
            "ref": ref,
            "v": version,
            "snapshot": encode(tables),
            "source": tid if draft else None,
        },
    )
    return ref


def launch(store: Store, task: Task | None, cid: UUID, month: str, ref: str | None) -> Doc:
    m = store.machine
    if not task:
        task = m.start(month=month, input_id=ref)
        store.save(task, "start", actor=store.user, conversation=cid)
    elif ref:
        action: Literal["update_input", "adjust_input"] = (
            "update_input" if task.stage == "input_selection" else "adjust_input"
        )
        task = m.resume(
            Command(task_id=task.id, expected_revision=task.revision, action=action, input_id=ref)
        )
        store.save(task, action, actor=store.user, conversation=cid)
    command = Command(
        task_id=task.id,
        expected_revision=task.revision,
        action="generate" if task.stage == "input_selection" else "regenerate",
        confirmed=True,
    )
    return store.save(m.resume(command), command.action, actor=store.user, conversation=cid)


def decide(request: Request, tid: UUID, data: Choice) -> Doc:
    with session(request, write=True) as store:
        store.source_turn = tid
        conn = store.conn
        row = conn.execute(
            text("""SELECT t.schedule,t.conversation_id FROM chat_turn t JOIN conversation c
            ON c.id=t.conversation_id WHERE t.id=:tid AND c.owner_id=:u AND t.status='completed'
            AND t.schedule IS NOT NULL FOR UPDATE OF t"""),
            {"tid": tid, "u": store.user},
        ).first()
        if not row:
            raise HTTPException(404, "排程卡片不可用")
        p = dict(row.schedule)
        cid = row.conversation_id
        action = p["action"]
        promoting = p.get("decision") == "trial" and data.action in ("apply", "discard")
        if p["handled"] and not promoting:
            if p["decision"] == data.action and p["expected"] == data.expected_revision:
                return p
            raise Rejected("卡片已处理，请重新打开会话。")
        if data.action == "discard":
            if action != "change":
                raise Rejected("此卡片没有草稿")
            if not conn.execute(
                text("""UPDATE input_draft SET status='cancelled',decided_at=now()
                WHERE turn_id=:tid AND status='pending'"""),
                {"tid": tid},
            ).rowcount:
                raise Rejected("草稿已处理")
        else:
            if (action, data.action) not in {
                ("start", "run"),
                ("trial", "run"),
                ("regenerate", "run"),
                ("fork", "run"),
                ("sync", "run"),
                ("change", "trial"),
                ("change", "apply"),
            }:
                raise Rejected("卡片不支持此操作")
            task = store.load(p["task_id"], lock=True) if p["task_id"] else None
            rev = task.revision if task else 0
            if promoting and (
                not task or not task.state.simulation or task.state.input_id != p.get("trial_id")
            ):
                raise Rejected("试算已被替换，请核对最新任务。")
            if (not promoting and rev != p["revision"]) or rev != data.expected_revision:
                raise Rejected("任务版本已变化，请重新发送指令并核对最新方案。")
            month = p["month"]
            params = scope(conn, store.user, month)
            version = current(conn, params)
            if action == "fork":
                result = resume(
                    store,
                    p["task_id"],
                    Decision(
                        conversation_id=cid, action="fork", expected_revision=p["parent_revision"]
                    ),
                )
            else:
                if version != p["version"]:
                    raise Rejected("生效输入已变化，请重新发起请求。")
                draft = None
                if action == "change":
                    draft = card(conn, tid)
                    if (
                        not draft
                        or draft["status"] != "pending"
                        or draft["base_version"] != version
                    ):
                        raise Rejected("约束草稿已过期或存在版本冲突，请重新提议。")
                    if data.action == "apply":
                        did = UUID(draft["id"])
                        if not conn.execute(
                            text("""UPDATE input_draft SET status='applied',
                            decided_at=now(),applied_version=:v WHERE id=:id AND status='pending'
                            AND expires_at>clock_timestamp() AND workspace_id=:w AND month=:month"""),
                            {
                                "v": version + 1,
                                "id": did,
                                "w": store.space,
                                "month": params["month"],
                            },
                        ).rowcount:
                            raise Rejected("草稿已变化，请重新提议。")
                        apply_changes(conn, params, draft["changes"], store.user, did)
                        version += 1
                ref = None
                if action == "trial" or data.action == "trial":
                    ref = bind_trial(store, month, version, draft, tid)
                    p["trial_id"] = ref
                elif action != "regenerate":
                    ref = store.bind(month, version)
                result = launch(store, task, cid, month, ref)
            p.update(task_id=result["id"], revision=result["revision"])
        from app.audit import record

        record(
            conn,
            store.user,
            "task.card." + data.action,
            p.get("task_id") or tid,
            trace=tid,
            revision=p.get("revision"),
        )
        p.update(handled=True, decision=data.action, expected=data.expected_revision)
        conn.execute(
            text("UPDATE chat_turn SET schedule=cast(:p as jsonb) WHERE id=:tid"),
            {"p": encode(p), "tid": tid},
        )
        return p
