"""Model adapters are mocked only at the HTTP boundary. Tools read real PostgreSQL."""

import os
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.db import engine, verify_target
from app.inputs.samples import seed_inputs


@pytest.fixture(autouse=True)
def isolated_worker_heartbeat() -> None:
    # Release checks use a disposable database. Tests claim jobs themselves, so
    # running the full worker here would race them for queued jobs.
    if os.getenv("FP_TEST_HEARTBEAT") == "1" and os.getenv("FP_TEST_LIVE") != "1":
        if os.getenv("FORGEPILOT_MODE") != "demo":
            raise RuntimeError("Test heartbeat requires an isolated demo database")
        from app.worker import heartbeat

        heartbeat()


@pytest.fixture
def turn() -> Iterator[UUID]:
    yield from temporary_turn()


@pytest.fixture
def other_turn() -> Iterator[UUID]:
    yield from temporary_turn()


def temporary_turn() -> Iterator[UUID]:
    if os.getenv("FORGEPILOT_MODE") != "demo":
        pytest.skip("demo only")
    tid = uuid4()
    params = {"id": tid, "s": "test-" + tid.hex}
    with engine.begin() as conn:
        verify_target(conn)
        conn.execute(text("INSERT INTO workspace(id,name) VALUES (:s,:s)"), params)
        conn.execute(
            text("INSERT INTO chat_user VALUES (:id,:s,'disabled',:s,'{admin,planner}')"), params
        )
        conn.execute(
            text("INSERT INTO conversation(id,owner_id,title) VALUES (:id,:id,:s)"), params
        )
        conn.execute(
            text("""INSERT INTO chat_turn(id,conversation_id,request_key,provider,model,question,status)
             VALUES (:id,:id,:id,'demo','demo','test','streaming')"""),
            params,
        )
        seed_inputs(conn, params["s"])
        conn.execute(
            text("UPDATE production_demand SET quantity=473 WHERE workspace_id=:s AND code='A'"),
            params,
        )
    try:
        yield tid
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM chat_user WHERE id=:id"), params)
            conn.execute(text("DELETE FROM workspace WHERE id=:s"), params)
