"""Finish interrupted turns atomically from a worker or an authorized SSE read."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import supervisor
from app.events import emit
from app.worker_health import OFFLINE_SECONDS, worker_state

INTERRUPTED = "后台生成服务中断，本次回答未完成，请稍后重新提问"
STALLED = "生成中断，请重新提问"


def expire_turns(conn: Connection, tid: UUID | None = None) -> bool:
    # A worker sweeps stalled streams. A subscriber may also release its own
    # queued turn during an outage. Never scan unrelated turns from the API.
    target = "id=:tid AND" if tid is not None else ""
    eligible = "status='streaming' AND updated_at < now()-interval '4 minutes'"
    offline = tid is not None and worker_state(conn) == "offline"
    if offline:
        eligible = """status IN ('queued','streaming')
            AND updated_at <= now()-make_interval(secs=>:seconds)"""
    rows = (
        conn.execute(
            text(f"""SELECT id FROM chat_turn WHERE {target} {eligible}
            FOR UPDATE SKIP LOCKED"""),
            {"tid": tid, "seconds": OFFLINE_SECONDS},
        )
        .scalars()
        .all()
    )
    if not rows:
        return False
    # Recheck after acquiring the turn lock. A heartbeat may have just recovered.
    if offline and worker_state(conn) != "offline":
        return False
    reason = INTERRUPTED if offline else STALLED
    for turn in rows:
        conn.execute(
            text("UPDATE chat_turn SET status='failed',error=:reason WHERE id=:id"),
            {"id": turn, "reason": reason},
        )
        if state := supervisor.latest(conn, turn):
            supervisor.stop(state, reason)
            supervisor.publish(conn, turn, state)
        emit(conn, turn, "turn.done", {"status": "failed", "error": reason})
    return True
