"""Administrative operations never accept a workspace from the browser."""

import secrets
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.audit import record
from app.auth import Credentials, hashed, identify
from app.db import engine, verify_target
from app.rbac import ROLES

router = APIRouter(prefix="/api/v1/members")


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[Literal["admin", "planner", "viewer"]] = Field(min_length=1, max_length=3)
    enabled: StrictBool


class Create(Credentials, Assignment):
    pass


def admin(conn: Connection, request: Request) -> str:
    verify_target(conn)
    identify(conn, request)
    return str(request.state.profile["workspace_id"])


@router.get("")
def members(request: Request) -> dict[str, Any]:
    with engine.begin() as conn:
        space = admin(conn, request)
        users = conn.execute(
            text("""SELECT id,username,roles,enabled FROM chat_user
            WHERE workspace_id=:w ORDER BY username"""),
            {"w": space},
        ).mappings()
        return {
            "roles": {k: sorted(v) for k, v in ROLES.items()},
            "users": [dict(u) for u in users],
        }


@router.post("", status_code=201)
def create(request: Request, data: Create) -> dict[str, UUID]:
    uid = uuid4()
    salt = secrets.token_hex(16)
    try:
        with engine.begin() as conn:
            space = admin(conn, request)
            conn.execute(
                text("""INSERT INTO chat_user(id,username,password_hash,workspace_id,roles,enabled)
                VALUES(:id,:name,:pw,:w,:roles,:enabled)"""),
                {
                    "id": uid,
                    "name": data.username,
                    "pw": salt + ":" + hashed(data.password, salt),
                    "w": space,
                    "roles": sorted(set(data.roles)),
                    "enabled": data.enabled,
                },
            )
            record(
                conn,
                request.state.profile["id"],
                "member.create",
                uid,
                roles=data.roles,
                enabled=data.enabled,
                trace=request.state.trace,
            )
    except IntegrityError:
        raise HTTPException(409, "用户名不可用") from None
    return {"id": uid}


@router.patch("/{uid}")
def assign(request: Request, uid: UUID, data: Assignment) -> dict[str, bool]:
    with engine.begin() as conn:
        # Serialize competing administrator changes before locking any member rows.
        from app.auth import cookie, digest

        conn.execute(
            text("""SELECT pg_advisory_xact_lock(hashtext(w.id)) FROM workspace w JOIN chat_user u ON u.workspace_id=w.id
           JOIN chat_session s ON s.user_id=u.id WHERE s.digest=:d"""),
            {"d": digest(request.cookies.get(cookie, ""))},
        )
        space = admin(conn, request)
        if uid == request.state.profile["id"]:
            raise HTTPException(409, "请由其他管理员修改你的账号，不能自行改权或停用")
        previous = conn.execute(
            text("SELECT roles,enabled FROM chat_user WHERE workspace_id=:w AND id=:id FOR UPDATE"),
            {"w": space, "id": uid},
        ).first()
        if previous is None:
            raise HTTPException(404, "成员不存在")
        changed = conn.scalar(
            text("""UPDATE chat_user SET roles=:roles,enabled=:enabled
            WHERE id=:id AND workspace_id=:w RETURNING id"""),
            {"roles": sorted(set(data.roles)), "enabled": data.enabled, "id": uid, "w": space},
        )
        if not changed:
            raise HTTPException(404, "成员不存在")
        record(
            conn,
            request.state.profile["id"],
            "member.update",
            uid,
            trace=request.state.trace,
            roles=sorted(set(data.roles)),
            enabled=data.enabled,
            previous_roles=previous.roles,
            previous_enabled=previous.enabled,
        )
        if not data.enabled:
            conn.execute(text("DELETE FROM chat_session WHERE user_id=:id"), {"id": uid})
    return {"ok": True}
