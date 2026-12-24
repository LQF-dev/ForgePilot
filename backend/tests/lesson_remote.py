"""Standalone restart drill. Stop dev workers first. Uses only a temporary demo workspace."""

import os
import subprocess
import sys
import time

from conftest import temporary_turn
from test_navigation import login
from test_task_store import URL, advance, post

from app.db import engine, verify_target
from app.planning import dispatch, jobs


def run() -> None:
    with engine.connect() as conn:
        verify_target(conn)
    if os.getenv("FORGEPILOT_MODE") != "demo":
        raise SystemExit("demo only")
    os.environ["FORGEPILOT_SOLVER_URL"] = "http://127.0.0.1:18963"
    os.environ.pop("FORGEPILOT_SOLVER_TOKEN", None)
    from threading import Thread

    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config("app.scheduling.demo_remote:app", host="127.0.0.1", port=18963)
    )
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            if not thread.is_alive():
                raise RuntimeError("Demo engine failed to start")
            time.sleep(0.1)
        else:
            raise RuntimeError("Engine startup timeout")
        for turn in temporary_turn():
            client = login(turn)
            first = post(client, URL, turn, month="2027-01", strategies=["demand_first"])
            tid = first["id"]
            advance(client, first, turn, "generate", confirmed=True)
            job = jobs.claim("lesson", tid)
            assert job is not None, "Stop dev worker first"
            dispatch.execute_job(job)
            path = f"{URL}/{tid}"
            status = client.get(path + "/jobs").json()[0]
            assert status["status"] == "unknown"
            second = post(client, URL, turn, month="2027-01", strategies=["demand_first"])
            advance(client, second, turn, "generate", confirmed=True, status=409)
            for i in (1, 2):
                if i == 1:
                    time.sleep(2.1)
                else:
                    check = client.post(path + "/checks/" + status["remote_key"])
                    assert check.status_code == 200, check.text
                subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import sys;from app.planning.remote import probe;assert probe(sys.argv[1])",
                        tid,
                    ],
                    check=True,
                )
                status = client.get(path + "/jobs").json()[0]
                print(i, status["status"], status["check_count"])
                assert status["attempt"] == 1 and status["check_count"] == i
            assert dispatch.merge_ready(tid) and not dispatch.merge_ready(tid)
            assert client.get(path).json()["stage"] == "plan_comparison"
            print("PASS F07: 1 POST, 2 lookups in fresh processes, 1 merge")
    finally:
        server.should_exit = True
        thread.join(timeout=5)


if __name__ == "__main__":
    run()
