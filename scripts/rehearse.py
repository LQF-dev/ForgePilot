"""Child process in a freshly unpacked Windows release candidate only."""

import json
import os
import secrets
import socket
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path.cwd()
DATA = ROOT / ".local/pgdata"
BIN = ROOT / ".local/package/native/bin"
PY = ROOT / "backend/.venv/Scripts/python.exe"
PORTS = (55433, 55434, 18184, 15174)


def run(*cmd, cwd="backend"):
    print(">", *map(str, cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def pg(*args):
    run(BIN / "pg_ctl.exe", "-D", DATA, "-w", *args, cwd=ROOT)


def start():
    pg("start", "-l", ROOT / ".local/test.log", "-o", "-h 127.0.0.1 -p 55434")


def tests(xml, *args):
    run(PY, "-m", "pytest", "-q", "--junitxml", xml, *args)
    suite = ElementTree.parse(xml).find("testsuite")
    if suite is None or not int(suite.attrib["tests"]) or int(suite.attrib["skipped"]):
        raise RuntimeError("Missing or skipped test cases")
    return int(suite.attrib["tests"])


def smoke(out):
    children = []
    try:
        for cwd, cmd in [
            (
                "backend",
                [
                    PY,
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "18184",
                ],
            ),
            ("backend", [PY, "-m", "app.worker"]),
            (
                "web",
                [
                    "node",
                    "--input-type=module",
                    "-e",
                    "import {preview} from 'vite';await preview({configFile:false,preview:{port:15174,strictPort:true,host:'127.0.0.1',proxy:{'/api':'http://127.0.0.1:18184'}}})",
                ],
            ),
        ]:
            children.append(subprocess.Popen(cmd, cwd=cwd))
        run(PY, "scripts/smoke.py", "15174", cwd=ROOT)
        if any(p.poll() is not None for p in children):
            raise RuntimeError("Service exited")
        os.environ["FP_TEST_LIVE"] = "1"
        return tests(out / "live.xml", "tests/test_resume.py")
    finally:
        for p in reversed(children):
            p.terminate()
            p.wait(timeout=15)


def main():
    out = Path(sys.argv[1])
    if (
        not ROOT.name.startswith("trial-")
        or not (ROOT / "MANIFEST.json").is_file()
        or (ROOT / ".env").exists()
        or DATA.exists()
    ):
        raise RuntimeError("Expected a new release rehearsal directory")
    for port in PORTS:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    run(sys.executable, "scripts/install_pg.py", cwd=ROOT)
    run("uv", "sync", "--locked")
    run(
        PY,
        "-m",
        "ruff",
        "format",
        "--check",
        "app",
        "tests",
        "migrations",
        "../scripts/release.py",
        "../scripts/rehearse.py",
        "../scripts/test_release.py",
    )
    run(PY, "-m", "ruff", "check", "app", "tests", "migrations", "../scripts")
    run(PY, "-m", "mypy", "app")
    run(PY, "scripts/test_release.py", cwd=ROOT)
    npm = "npm.cmd"
    run(npm, "ci", "--no-audit", "--no-fund", cwd="web")
    run(npm, "run", "check", cwd="web")
    run(npm, "run", "build", cwd="web")
    secret = secrets.token_hex(24)
    os.environ.update(FORGEPILOT_REHEARSAL="1", FORGEPILOT_MODE="demo", FORGEPILOT_PASSWORD=secret)
    pw = ROOT / ".local/init.pw"
    try:
        pw.write_text(secret, encoding="ascii")
        run(
            BIN / "initdb.exe",
            "-D",
            DATA,
            "-U",
            "forgepilot",
            "--pwfile=" + str(pw),
            "-A",
            "scram-sha-256",
            "-E",
            "UTF8",
            "--locale=C",
        )
    finally:
        pw.unlink(missing_ok=True)
    try:
        start()
        run(PY, "-m", "app.create_local_db")
        run(PY, "-m", "alembic", "upgrade", "0013")
        run(PY, "-m", "app.seed")
        run(
            PY,
            "-c",
            "from app.db import engine,verify_target\nwith engine.begin() as c:\n verify_target(c)\n assert c.exec_driver_sql(\"UPDATE production_demand SET quantity=377 WHERE workspace_id='demo' AND code='A'\").rowcount==1",
        )
        run(PY, "-m", "app.bootstrap")
        pg("stop", "-m", "fast")
        start()
        run(PY, "-m", "app.bootstrap")
        run(
            PY,
            "-c",
            "from app.db import engine,verify_target\nwith engine.begin() as c:\n verify_target(c)\n assert c.exec_driver_sql(\"SELECT quantity FROM production_demand WHERE workspace_id='demo' AND code='A'\").scalar_one()==377",
        )
        run(PY, "-m", "app.recovery", "check")
        os.environ["FP_TEST_HEARTBEAT"] = "1"
        try:
            count = tests(out / "tests.xml", "--ignore=tests/test_resume.py")
        finally:
            del os.environ["FP_TEST_HEARTBEAT"]
        run(PY, "-m", "app.recovery", "check")
        run(PY, "-m", "app.recovery", "backup")
        (archive,) = (ROOT / ".local/backups").glob("*.fpb")
        run(PY, "-m", "app.recovery", "drill", archive)
        count += smoke(out)
        (out / "checks.json").write_text(
            json.dumps(
                {
                    "tests": count,
                    "live_sse": "passed",
                    "migration": "base -> 0013 -> 0014 -> restart -> 0014",
                    "retained_quantity": 377,
                    "frontend": "built",
                    "recovery_drill": "passed",
                    "smoke": "passed",
                },
                indent=2,
            )
        )
    finally:
        if (DATA / "postmaster.pid").exists():
            pg("stop", "-m", "fast")


if __name__ == "__main__":
    main()
