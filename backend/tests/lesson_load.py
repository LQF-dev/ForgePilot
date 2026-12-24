"""Bounded local-only demo benchmark. Run from backend with uv and the project .env."""

import argparse
import json
import math
import os
import platform
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

import httpx
from sqlalchemy import text

from app.db import engine, verify_target

BASE = "http://127.0.0.1:15173/api/v1/"
BUDGET = {"first_ms": 10000, "event_ms": 1500, "resume_ms": 3000, "plan_ms": 15000}


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE, trust_env=False, timeout=30, headers={"X-ForgePilot": "web"})


def exercise(token):
    with client() as api:
        api.cookies.set("fp_session", token)

        def send(path, **body):
            return (
                api.post(path, json=body, headers={"Idempotency-Key": str(uuid4())})
                .raise_for_status()
                .json()["id"]
            )

        cid = send("conversations", title="performance")
        start = time.perf_counter()
        tid = send(
            f"conversations/{cid}/turns", question="查询2027年1月产品A的需求", provider="demo"
        )
        seq = 0
        received = {}
        times = {}
        done = False
        for attempt in range(2):
            resumed = time.perf_counter()
            with api.stream(
                "GET", f"turns/{tid}/events", headers={"Last-Event-ID": str(seq)}
            ) as stream:
                stream.raise_for_status()
                kind = ""
                for line in stream.iter_lines():
                    if line.startswith("id: "):
                        if int(line[4:]) != seq + 1:
                            raise RuntimeError("SSE sequence gap")
                        seq += 1
                    if line.startswith("event: "):
                        kind = line[7:]
                    if not line.startswith("data: "):
                        continue
                    received[seq] = time.time()
                    if attempt:
                        times.setdefault("resume_ms", (time.perf_counter() - resumed) * 1000)
                    if kind == "delta":
                        times.setdefault("first_ms", (time.perf_counter() - start) * 1000)
                        if not attempt:
                            break
                    if kind == "turn.done":
                        done = json.loads(line[6:])["status"] == "completed"
                        break
        if not done or not {"resume_ms", "first_ms"} <= times.keys():
            raise RuntimeError("Incomplete stream")
        with engine.connect() as conn:
            events = conn.execute(
                text("SELECT seq,extract(epoch from emitted_at) FROM turn_event WHERE turn_id=:t"),
                {"t": tid},
            ).all()
        if len(events) != seq:
            raise RuntimeError("Missing persisted events")
        times["event_ms"] = [max(0, (received[i] - float(stamp)) * 1000) for i, stamp in events]
        task = send("tasks", conversation_id=cid, month="2027-01")
        start = time.perf_counter()
        send(
            f"tasks/{task}/resume",
            conversation_id=cid,
            expected_revision=1,
            action="generate",
            confirmed=True,
        )
        while time.perf_counter() - start < 45:
            result = api.get(f"tasks/{task}").raise_for_status().json()
            if result["status"] != "running":
                if result["stage"] != "plan_comparison" or not result["state"]["candidate_ids"]:
                    raise RuntimeError("No candidates")
                times["plan_ms"] = (time.perf_counter() - start) * 1000
                return times
            time.sleep(0.2)
        raise TimeoutError("Planning timeout")


def measure(count, concurrency):
    if os.getenv("FORGEPILOT_MODE") != "demo" or os.getenv("FORGEPILOT_SOLVER_URL"):
        raise RuntimeError("Local demo only")
    with engine.connect() as conn:
        verify_target(conn)
    credentials = {"username": "load-" + uuid4().hex[:22], "password": uuid4().hex}
    with client() as api:
        api.post("auth/register", json=credentials).raise_for_status()
        try:
            api.post("auth/login", json=credentials).raise_for_status()
            config = api.get("monitor").raise_for_status().json()["config"]
            if config["solver"] != "local":
                raise RuntimeError("Stop external solver first")
            samples = {k: [] for k in BUDGET}
            errors = []
            start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                futures = [pool.submit(exercise, api.cookies["fp_session"]) for _ in range(count)]
                for future in futures:
                    try:
                        timing = future.result()
                    except Exception as exc:  # noqa: BLE001 - collect failures, never log payloads
                        errors.append(type(exc).__name__)
                        continue
                    for k, v in timing.items():
                        samples[k].extend(v if isinstance(v, list) else [v])
            duration = time.perf_counter() - start
            summary = {}
            passed = not errors
            for key, values in samples.items():
                if not values:
                    continue
                values.sort()
                p95 = values[math.ceil(0.95 * len(values)) - 1]
                summary[key] = {
                    "n": len(values),
                    "p50": round(values[(len(values) - 1) // 2]),
                    "p95": round(p95),
                    "budget": BUDGET[key],
                }
                passed = passed and p95 <= BUDGET[key]
            print(
                json.dumps(
                    {
                        "utc": datetime.now(UTC).isoformat(),
                        "os": platform.system(),
                        "cpu_threads": os.cpu_count(),
                        "python": platform.python_version(),
                        "config": config["version"],
                        "model": "demo",
                        "flows": count,
                        "concurrency": concurrency,
                        "seconds": round(duration, 2),
                        "failed": len(errors),
                        "failure_pct": round(100 * len(errors) / count, 2),
                        "errors": errors,
                        "timings": summary,
                        "passed": passed,
                    },
                    indent=2,
                )
            )
            return passed
        finally:
            with engine.begin() as conn:
                verify_target(conn)
                space = conn.scalar(
                    text(
                        """DELETE FROM chat_user WHERE username=:username AND workspace_id='personal-'||id::text RETURNING workspace_id"""
                    ),
                    {"username": credentials["username"]},
                )
                if space:
                    conn.execute(text("DELETE FROM workspace WHERE id=:w"), {"w": space})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--flows", type=int, default=6, choices=range(1, 51))
    parser.add_argument("--concurrency", type=int, default=2, choices=range(1, 9))
    args = parser.parse_args()
    raise SystemExit(0 if measure(args.flows, args.concurrency) else 1)
