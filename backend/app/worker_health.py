"""Service-level heartbeat. Job leases are managed by their own workers."""

import time
from typing import Literal

from fastapi import HTTPException
from sqlalchemy.engine import Connection

State = Literal["online", "suspected", "offline", "unknown"]
SUSPECT_SECONDS = 20
OFFLINE_SECONDS = 60
_started = time.monotonic()
ONLINE_SQL = f"""EXISTS(SELECT 1 FROM worker_heartbeat WHERE name='default'
AND seen_at > now() - interval '{SUSPECT_SECONDS} seconds')"""


def worker_state(conn: Connection) -> State:
    # DB errors must propagate, never convert a lost connection into a failed turn.
    age = conn.exec_driver_sql("""SELECT extract(epoch FROM clock_timestamp()-seen_at)
        FROM worker_heartbeat WHERE name='default'""").scalar_one_or_none()
    if age is None:
        return "unknown" if time.monotonic() - _started < OFFLINE_SECONDS else "offline"
    if age >= OFFLINE_SECONDS:
        return "offline"
    return "suspected" if age >= SUSPECT_SECONDS else "online"


def require_worker(conn: Connection) -> None:
    if worker_state(conn) == "offline":
        raise HTTPException(503, "后台处理服务暂不可用，请稍后重试")
