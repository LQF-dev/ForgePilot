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
    while all(p.poll() is None for p in processes):
        if stop_file.exists():
            raise SystemExit(0)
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
