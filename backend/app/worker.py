"""Chat and scheduling worker with independent liveness and lease renewal."""

import logging
import time
from threading import Thread
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.db import engine, verify_target
from app.generation import run_one
from app.navigation import expire_actions
from app.planning.dispatch import work
from app.planning.remote import monitor
from app.reports.worker import work as report_work


def heartbeat() -> None:
    with engine.begin() as conn:
        verify_target(conn)
        expire_actions(conn)
        conn.exec_driver_sql("""INSERT INTO worker_heartbeat (name) VALUES ('default')
           ON CONFLICT (name) DO UPDATE SET seen_at=now()""")


def pulse() -> None:
    from app.monitoring import prune

    next_cleanup = 0.0
    while True:
        try:
            heartbeat()
            if time.monotonic() >= next_cleanup:
                next_cleanup = time.monotonic() + 300
                prune()
        except SQLAlchemyError:
            logging.getLogger(__name__).warning("Heartbeat unavailable, retrying")
        time.sleep(5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    worker_id = uuid4().hex
    Thread(target=monitor, daemon=True).start()
    Thread(target=work, daemon=True).start()
    for slot in range(3):
        Thread(target=work, args=(f"{worker_id}/{slot}",), daemon=True).start()
    Thread(target=report_work, daemon=True).start()
    for slot in range(2):
        Thread(target=report_work, args=(f"{worker_id}/report/{slot}",), daemon=True).start()
    Thread(target=pulse, daemon=True).start()
    while True:
        try:
            if not run_one():
                time.sleep(0.5)
        except (SQLAlchemyError, RuntimeError, ValueError, KeyError, HTTPException) as exc:
            logging.getLogger(__name__).error("Worker failure: %s", type(exc).__name__)
            time.sleep(3)
