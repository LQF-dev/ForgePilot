"""Fixed roles, evaluated from the current database row inside each transaction."""

from typing import Any
from uuid import UUID

from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.engine import Connection

READ = {"chat.use", "inputs.read", "tasks.read", "reports.read"}
ROLES = {
    "admin": {"members.manage", "audit.read", "monitor.read"},
    "viewer": READ,
    "planner": READ
    | {"inputs.write", "inputs.confirm", "tasks.write", "tasks.confirm", "reports.generate"},
}


def permissions(roles: list[str]) -> set[str]:
    return set().union(*(ROLES[r] for r in roles))


def required(request: Request) -> set[str]:
    route = request.scope["route"].path.removeprefix("/api/v1/")
    read = request.method == "GET"
    if route == "me":
        return set()
    if route in ("monitor", "monitor/{ref}", "monitor/explorer/view") and read:
        return {"monitor.read"}
    if route == "audit" and read:
        return {"audit.read"}
    if route.startswith("members"):
        return {"members.manage"}
    if route.startswith(("inputs/", "input-versions/")):
        return {"inputs.read" if read else "inputs.write"}
    if route.startswith("input-drafts/"):
        return {"inputs.write", "inputs.confirm"}
    if route.startswith("scheduling/"):
        return {"tasks.write"}
    if route.startswith("tasks"):
        return {"tasks.read" if read else "tasks.write"}
    if route.startswith("reports"):
        return {"reports.read" if read or route == "reports/preview" else "reports.generate"}
    if route.startswith("turns/"):
        if route.endswith("/draft"):
            return {"inputs.write"}
        if route.endswith("/schedule"):
            return {"tasks.write", "tasks.confirm", "inputs.confirm"}
        if "/report" in route:
            return {"reports.generate"}
    if route.startswith(("conversations", "turns/")):
        return {"chat.use"}
    raise HTTPException(403, "操作尚未授权")


def principal(conn: Connection, uid: str | UUID, *, lock: bool = False) -> dict[str, Any]:
    row = (
        conn.execute(
            text(
                "SELECT id,username,workspace_id,roles,enabled FROM chat_user WHERE id=:id"
                + (" FOR SHARE" if lock else "")
            ),
            {"id": uid},
        )
        .mappings()
        .first()
    )
    if not row or not row["enabled"]:
        raise HTTPException(401, "账号不可用，请重新登录")
    return {**row, "permissions": sorted(permissions(row["roles"]))}


def require(conn: Connection, uid: str | UUID, permission: str, *, lock: bool = True) -> None:
    if permission not in principal(conn, uid, lock=lock)["permissions"]:
        raise HTTPException(403, "当前角色无权执行此操作，请联系工作空间管理员")


def turn_permissions(conn: Connection, tid: UUID, *, lock: bool = False) -> set[str]:
    row = conn.execute(
        text(
            """SELECT u.roles FROM chat_turn t JOIN conversation c ON c.id=t.conversation_id
        JOIN chat_user u ON u.id=c.owner_id WHERE t.id=:id AND u.enabled"""
            + (" FOR SHARE OF u" if lock else "")
        ),
        {"id": tid},
    ).first()
    return permissions(row.roles) if row else set()
