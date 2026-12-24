"""Independent solver slots and a recoverable fan-in consumer."""

import json
import logging
import subprocess
import sys
import time
from datetime import date

from sqlalchemy import text

from app.scheduling.engine import ALGORITHM_VERSION, Candidate, Preview
from app.scheduling.strategies import Rows
from app.scheduling.validation import Allocation, InvalidPlan, validate

from .jobs import claim, renew, settle, sweep, transaction
from .models import Status
from .store import Doc, Store


def execute_job(job: Doc) -> None:
    logging.getLogger(__name__).info(
        "trace_id=%s task_id=%s operation_id=%s strategy=%s attempt=%s",
        job["task_id"],
        job["task_id"],
        job["operation_id"],
        job["strategy"],
        job["attempt"],
    )
    if job.get("remote_url"):
        from .remote import submit

        submit(job)
        return
    payload: bytes | None = json.dumps(
        {k: job[k] for k in ("month", "version", "snapshot", "strategy")}
    ).encode()
    try:
        with subprocess.Popen(
            [sys.executable, "-m", "app.scheduling.solve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as child:
            try:
                while True:
                    try:
                        output, _ = child.communicate(payload, timeout=15)
                        break
                    except subprocess.TimeoutExpired:
                        payload = None
                        if not renew(job):
                            return
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
    except OSError:
        settle(job, error="PROCESS_ERROR")
        return
    if child.returncode == 0:
        try:
            parsed = json.loads(output)
            if not isinstance(parsed, list):
                raise TypeError("Invalid solver response")
        except (ValueError, TypeError):
            settle(job, error="PROCESS_OUTPUT")
        else:
            settle(job, json.dumps(parsed))
    elif child.returncode == 42:
        settle(job, error="INVALID_RESULT", transient=False)
    else:
        settle(job, error="SOLVER_ERROR")


def merge_ready(task_id: str | None = None) -> bool:
    with transaction() as conn:
        sql = """SELECT e.task_id,e.operation_id,e.seq,t.user_id FROM planning_outbox e
            JOIN planning_task t ON t.id=e.task_id AND t.revision=e.seq
            WHERE e.operation_id IS NOT NULL AND e.consumed_at IS NULL AND t.status='running'
            AND EXISTS(SELECT FROM planning_job j WHERE j.operation_id=e.operation_id)
            AND NOT EXISTS(SELECT FROM planning_job j WHERE j.operation_id=e.operation_id
                AND j.status NOT IN ('succeeded','failed'))"""
        if task_id:
            sql += " AND t.id=:task"
        event = conn.execute(
            text(sql + " ORDER BY e.created_at LIMIT 1"), {"task": task_id}
        ).first()
        if not event:
            return False
        store = Store(conn, str(event.user_id), write=True)
        live = store.load(event.task_id, lock=True)
        op = live.state.pending
        if live.revision != event.seq or not op or op.operation_id != event.operation_id:
            return False
        jobs = conn.execute(
            text("""SELECT strategy,status,result,error FROM planning_job
            WHERE task_id=:task AND operation_id=:op AND generation=:g AND task_revision=:r
            ORDER BY ordinal"""),
            {"task": live.id, "op": op.operation_id, "g": op.generation, "r": live.revision},
        ).all()
        expected = (op.strategy,) if op.strategy else live.state.strategies
        if tuple(j.strategy for j in jobs) != expected:
            raise RuntimeError("Incomplete strategy set")
        machine = store.machine
        data = machine._input(live.state.input_id)
        result = Preview(
            data.month, data.version, ALGORITHM_VERSION, data.demand, data.capacity, len(data.days)
        )
        grouped: dict[Rows, Candidate] = {}
        for j in jobs:
            if j.status == "failed":
                result.rejected[j.strategy] = j.error
                continue
            try:
                rows = tuple(
                    sorted(
                        Allocation(
                            date.fromisoformat(r["day"]), r["line"], r["product"], r["quantity"]
                        )
                        for r in j.result
                    )
                )
                metrics = validate(data, rows)
                if not metrics.produced:
                    raise InvalidPlan("空结果")
            except (ValueError, TypeError, KeyError, OverflowError):
                result.rejected[j.strategy] = "INVALID_RESULT"
                conn.execute(
                    text("""UPDATE planning_job SET status='failed',result=NULL,error='INVALID_RESULT'
                    WHERE operation_id=:op AND strategy=:s"""),
                    {"op": op.operation_id, "s": j.strategy},
                )
                continue
            grouped.setdefault(rows, Candidate([], rows, metrics)).strategies.append(j.strategy)
        result.candidates = list(grouped.values())
        after = machine.merge(live.id, live.revision, op.operation_id, result)
        store.save(
            after,
            "generation_ready" if after.status == Status.WAITING else "operation_failed",
            actor="worker",
        )
        return True


def work(owner: str | None = None) -> None:
    """A slot claims one job at a time. The coordinator never waits for a solver."""
    while True:
        try:
            if owner:
                job = claim(owner)
                if job:
                    execute_job(job)
                    continue
            else:
                sweep()
                if merge_ready():
                    continue
            time.sleep(0.5)
        except Exception as exc:  # noqa: BLE001 - isolate each polling cycle
            logging.getLogger(__name__).error("Planning worker %s: %s", owner, type(exc).__name__)
            time.sleep(3)


def run_pending(task_id: str) -> bool:
    """Synchronous drain for the chapter 43 exercises and integration tests."""
    changed = False
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        sweep(task_id)
        job = claim("lesson", task_id)
        if job:
            execute_job(job)
            changed = True
        elif merge_ready(task_id):
            return True
        else:
            with transaction() as conn:
                if not conn.scalar(
                    text("SELECT status='running' FROM planning_task WHERE id=:t"), {"t": task_id}
                ):
                    break
            time.sleep(0.1)
    return changed
