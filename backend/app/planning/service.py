"""A command is scoped to an authenticated user, resource and idempotency key."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError
from sqlalchemy import text

from app.auth import identify
from app.db import engine, verify_target
from app.rbac import require
from app.reports.analysis import Provider
from app.reports.export import Format
from app.reports.jobs import enqueue
from app.reports.models import Reference
from app.scheduling.inputs import InputError
from app.scheduling.validation import InvalidPlan

from .machine import Command, Rejected
from .models import Month, State
from .store import Doc, Store, encode


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: UUID
    month: Month | None = None
    input_version: StrictInt | None = Field(default=None, gt=0, le=2147483647)
    strategies: list[str] = Field(
        default_factory=lambda: list(State().strategies), min_length=1, max_length=3
    )


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: UUID
    expected_revision: StrictInt = Field(gt=0, le=9223372036854775807)
    action: Literal[
        "update_input",
        "adjust_input",
        "generate",
        "regenerate",
        "select",
        "confirm",
        "export",
        "finish",
        "retry",
        "retry_strategy",
        "dismiss_error",
        "cancel",
        "fork",
    ]
    input_version: StrictInt | None = Field(default=None, gt=0, le=2147483647)
    month: Month | None = None
    strategies: list[str] | None = Field(default=None, min_length=1, max_length=3)
    strategy: str | None = None
    candidate_id: str | None = None
    confirmed: StrictBool = False
    accept_gap: StrictBool = False
    accept_replacement: StrictBool = False
    review_token: UUID | None = None
    format: Format | None = None
    provider: Provider = "demo"
    baseline: Reference | None = None


@contextmanager
def session(request: Request, *, write: bool = False) -> Iterator[Store]:
    try:
        with engine.begin() as conn:
            if not write:
                conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            verify_target(conn)
            yield Store(conn, identify(conn, request), write=write)
    except (Rejected, InvalidPlan) as e:
        raise HTTPException(409, str(e)) from e
    except InputError as e:
        raise HTTPException(422, str(e)) from e
    except ValidationError as e:
        raise HTTPException(422, "策略、命令参数或任务快照无效") from e


def restore(store: Store, tid: str, revision: int | None = None) -> Doc:
    task = store.load(tid, revision)
    return store.view(task, historical=revision is not None)


def start(store: Store, body: Start) -> Doc:
    if body.input_version and not body.month:
        raise Rejected("指定输入版本时请提供月份")
    ref = store.bind(body.month, body.input_version) if body.month else None
    task = store.machine.start(month=body.month, input_id=ref, strategies=tuple(body.strategies))
    return store.save(task, "start", actor=store.user, conversation=body.conversation_id)


def resume(store: Store, tid: str, body: Decision) -> Doc:
    fork = body.action == "fork"
    t = store.load(tid, body.expected_revision if fork else None, lock=True)
    if t.revision != body.expected_revision:
        raise Rejected("任务版本已变化，请重新读取")
    retry_export = bool(
        body.action == "retry"
        and t.state.last_error
        and t.state.last_error.operation.kind == "export"
    )
    options = body.model_fields_set & {"format", "provider", "baseline"}
    if body.action != "export" and options - ({"format"} if retry_export else set()):
        raise Rejected("只有导出可指定报告参数，重试只能选择失败格式")
    args = body.model_dump(
        exclude_unset=True,
        exclude={
            "conversation_id",
            "review_token",
            "input_version",
            "format",
            "provider",
            "baseline",
        },
    )
    if body.action not in ("adjust_input", "update_input") and body.input_version is not None:
        raise Rejected("此动作不接受输入版本")
    if body.action != "confirm" and body.review_token is not None:
        raise Rejected("此动作不接受确认凭证")
    if fork:
        if set(args) != {"action", "expected_revision"}:
            raise Rejected("分支只接受历史版本")
        child = store.machine.fork(tid)
        return store.save(
            child,
            "fork",
            actor=store.user,
            conversation=body.conversation_id,
            parent_revision=t.revision,
        )
    if body.action in ("adjust_input", "update_input"):
        month = body.month or t.state.month
        if not month:
            raise Rejected("请补充月份")
        args["input_id"] = store.bind(month, body.input_version)
    if body.action == "confirm" and (
        not body.review_token
        or not store.conn.scalar(
            text("""SELECT 1 FROM planning_task
            WHERE id=:t AND review_token=:token AND review_until>clock_timestamp()"""),
            {"t": tid, "token": body.review_token},
        )
    ):
        raise Rejected("确认凭证失效，请重新选择候选并核对差异")
    cmd = Command.model_validate_json(encode({**args, "task_id": tid}))
    new = store.machine.resume(cmd)
    result = store.save(
        new,
        "retry_export" if retry_export else body.action,
        actor=store.user,
        conversation=body.conversation_id,
    )
    if new.state.pending and new.state.pending.kind == "export":
        enqueue(store, new, body.format, body.provider, body.baseline)
    return result


def execute(request: Request, key: UUID, body: Start | Decision, tid: str | None = None) -> Doc:
    with session(request, write=True) as store:
        if isinstance(body, Decision) and body.action in ("confirm", "export"):
            require(
                store.conn,
                store.user,
                "tasks.confirm" if body.action == "confirm" else "reports.generate",
            )
        params = {
            "u": store.user,
            "c": body.conversation_id,
            "resource": "task/" + tid if tid is not None else "start",
            "key": key,
        }
        if not store.conn.scalar(
            text("SELECT 1 FROM conversation WHERE id=:c AND owner_id=:u FOR KEY SHARE"), params
        ):
            raise HTTPException(404, "会话不存在")
        data = body.model_dump(mode="json", exclude_unset=True)
        previous = store.conn.execute(
            text("""SELECT request,response FROM planning_command
            WHERE user_id=:u AND resource=:resource AND key=:key"""),
            params,
        ).first()
        if previous:
            if previous.request != data:
                raise Rejected("幂等键已用于其他命令")
            request.state.resource = previous.response["id"]
            return dict(previous.response)
        if isinstance(body, Start):
            result = start(store, body)
        else:
            assert tid is not None
            result = resume(store, tid, body)
        request.state.resource = result["id"]
        store.conn.execute(
            text("""INSERT INTO planning_command(user_id,resource,key,task_id,request,response)
            VALUES(:u,:resource,:key,:tid,cast(:data as jsonb),cast(:result as jsonb))"""),
            {**params, "tid": result["id"], "data": encode(data), "result": encode(result)},
        )
        return result
