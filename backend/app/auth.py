"""Local accounts, one workspace per account."""

import hashlib
import hmac
import os
import secrets
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app import audit, rbac
from app.db import engine, verify_target
from app.inputs.samples import seed_inputs

router = APIRouter(prefix="/api/v1/auth")
cookie = "fp_session"


class Credentials(BaseModel):
    username: str = Field(min_length=2, max_length=36, pattern=r"^[\p{L}\p{N}_.-]+$")
    password: str = Field(min_length=10, max_length=128)


def hashed(password: str, salt: str) -> str:
    return hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=3, maxmem=64 * 1024**2
    ).hex()


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def identify(conn: Connection, request: Request) -> str:
    user = conn.scalar(
        text("""SELECT user_id FROM chat_session
        WHERE digest=:digest AND expires_at>now()"""),
        {"digest": digest(request.cookies.get(cookie, ""))},
    )
    if not user:
        raise HTTPException(401, "请先登录")
    needed = rbac.required(request)
    lock = (
        request.method != "GET"
        and conn.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "off"
    )
    profile = rbac.principal(conn, user, lock=lock)
    request.state.profile = profile
    if not needed.issubset(profile["permissions"]):
        raise HTTPException(403, "当前角色无权执行此操作，请联系工作空间管理员")
    return str(user)


@router.post("/register")
def register(data: Credentials) -> dict[str, str]:
    if os.getenv("FORGEPILOT_MODE") != "demo":
        raise HTTPException(403, "自助注册仅限本地演示环境")
    uid = str(uuid4())
    salt = secrets.token_hex(16)
    params = {
        "uid": uid,
        "space": "personal-" + uid,
        "name": data.username,
        "password": salt + ":" + hashed(data.password, salt),
    }
    try:
        with engine.begin() as conn:
            verify_target(conn)
            conn.execute(text("INSERT INTO workspace VALUES (:space,:name)"), params)
            conn.execute(
                text(
                    "INSERT INTO chat_user VALUES (:uid,:name,:password,:space,'{admin,planner}')"
                ),
                params,
            )
            seed_inputs(conn, params["space"])
            audit.record(conn, uid, "auth.register", uid)
    except IntegrityError:
        raise HTTPException(409, "用户名已存在") from None
    return {"username": data.username}


@router.post("/login")
def login(data: Credentials, response: Response, request: Request) -> dict[str, str]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id,password_hash,enabled FROM chat_user WHERE username=:name"),
            {"name": data.username},
        ).first()
    salt, stored = (
        row.password_hash.split(":") if row and ":" in row.password_hash else ("00" * 16, "")
    )
    if not hmac.compare_digest(hashed(data.password, salt), stored) or not row or not row.enabled:
        if row:
            with engine.begin() as conn:
                audit.record(
                    conn,
                    row.id,
                    "auth.login",
                    row.id,
                    outcome="denied",
                    trace=request.state.trace,
                    origin="system",
                )
        raise HTTPException(401, "用户名或密码错误")
    token = secrets.token_urlsafe(32)
    with engine.begin() as conn:
        rbac.principal(conn, row.id, lock=True)
        conn.execute(
            text("DELETE FROM chat_session WHERE digest=:old OR expires_at<=now()"),
            {"old": digest(request.cookies.get(cookie, ""))},
        )
        conn.execute(
            text("INSERT INTO chat_session(digest,user_id) VALUES (:d,:uid)"),
            {"d": digest(token), "uid": row.id},
        )
        audit.record(conn, row.id, "auth.login", row.id, trace=request.state.trace)
    response.set_cookie(
        cookie,
        token,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        max_age=604800,
        path="/api",
    )
    return {"username": data.username}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    with engine.begin() as conn:
        uid = conn.scalar(
            text("DELETE FROM chat_session WHERE digest=:d RETURNING user_id"),
            {"d": digest(request.cookies.get(cookie, ""))},
        )
        if uid:
            audit.record(conn, uid, "auth.logout", uid, trace=request.state.trace)
    response.delete_cookie(cookie, path="/api")
    return {"ok": True}
