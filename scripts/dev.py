"""Run foreground services together. PostgreSQL is managed separately."""

import os
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
stop_file = root / ".local" / "stop-dev"
if "--stop" in sys.argv:
    stop_file.parent.mkdir(exist_ok=True)
    stop_file.touch()
    for _ in range(50):
        if not stop_file.exists():
            break
        time.sleep(0.2)
    else:
        stop_file.unlink(missing_ok=True)
        raise SystemExit("No active dev launcher detected.")
    raise SystemExit(0)
env = os.environ.copy()
env.pop("FORGEPILOT_CONTAINER", None)
for line in (root / ".env").read_text(encoding="utf-8").splitlines():
    key, sep, value = line.partition("=")
    if sep and key.startswith("FORGEPILOT_") and key != "FORGEPILOT_CONTAINER":
        env[key] = value
python = str(root / "backend/.venv/Scripts/python.exe")
services = [
    (
        "backend",
        [python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "18180"],
    ),
    ("backend", [python, "-m", "app.worker"]),
    ("web", ["node", "node_modules/vite/bin/vite.js"]),
]
processes = []
try:
    for folder, args in services:
        processes.append(
            subprocess.Popen(args, cwd=root / folder, env=env if folder == "backend" else None)
        )
    # Only the worker can restart independently. API/web failures remain fatal.
    worker_index = next(i for i, (_, args) in enumerate(services) if args[-1] == "app.worker")
    started = time.monotonic()
    retry_at = None
    delay = 1
    while all(p.poll() is None for i, p in enumerate(processes) if i != worker_index):
        if stop_file.exists():
            raise SystemExit(0)
        worker = processes[worker_index]
        now = time.monotonic()
        if worker.poll() is not None:
            if retry_at is None:
                if now - started >= 60:
                    delay = 1
                retry_at = now + delay
                print(f"Worker exited ({worker.returncode}), restarting in {delay}s", flush=True)
                delay = min(30, delay * 2)
            elif now >= retry_at:
                folder, args = services[worker_index]
                try:
                    processes[worker_index] = subprocess.Popen(args, cwd=root / folder, env=env)
                    started = now
                except OSError as exc:
                    started = now
                    print(f"Worker restart failed: {exc}", flush=True)
                retry_at = None
        time.sleep(0.5)
    raise SystemExit("Service stopped unexpectedly. Check logs and port conflicts.")
except KeyboardInterrupt:
    pass
finally:
    for p in processes:
        if p.poll() is None:
            p.terminate()
    for p in processes:
        p.wait()
    stop_file.unlink(missing_ok=True)
