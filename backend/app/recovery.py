"""Local operator CLI. Restore only to a new, isolated PostgreSQL 16 cluster."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection, Engine

from app.archive import LOCAL, backup, compare, import_archive, schema, verified
from app.consistency import Doc, ensure, inspect_data
from app.db import database_url, engine, verify_target

BIN = LOCAL / "package" / "native" / "bin"
PORT = 55433
LIVE = LOCAL / "pgdata"
STAGING = LOCAL / "recovery"


def free(port: int) -> bool:
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


def verify_isolated(conn: Connection, path: Path, db: str) -> None:
    actual = Path(conn.exec_driver_sql("SHOW data_directory").scalar_one()).resolve()
    ensure(
        path.resolve() == actual
        and actual.parent.parent == STAGING.resolve()
        and actual != LIVE.resolve(),
        "ISOLATION_PATH",
    )
    ensure(
        conn.exec_driver_sql("SELECT current_database(),current_user,inet_server_port()").one()
        == (db, "forgepilot", PORT),
        "ISOLATION_DATABASE",
    )


def pg(tool: str, *args: str) -> None:
    subprocess.run(
        [str(BIN / (tool + ".exe")), *args],
        check=True,
        stdout=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )


@contextmanager
def isolated(root: Path) -> Iterator[Engine]:
    ensure(
        root.resolve().parent == STAGING.resolve() and not (root / "data").exists(), "STAGING_PATH"
    )
    ensure(free(PORT), "RESTORE_PORT_IN_USE")
    url = database_url().set(port=PORT)
    ensure(url.host == "127.0.0.1", "LOCAL_ONLY")
    data = root / "data"
    pw = root / "init.pw"
    try:
        with pw.open("x", encoding="utf8") as f:
            pw.chmod(0o600)
            f.write(str(url.password))
        pg(
            "initdb",
            "-D",
            str(data),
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
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    target = create_engine(url)
    try:
        pg(
            "pg_ctl",
            "-D",
            str(data),
            "-l",
            str(root / "restore.log"),
            "-o",
            f"-h 127.0.0.1 -p {PORT}",
            "-w",
            "start",
        )
        with admin.connect() as conn:
            verify_isolated(conn, data, "postgres")
            conn.exec_driver_sql("CREATE DATABASE forgepilot")
        with target.begin() as conn:
            verify_isolated(conn, data, "forgepilot")
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            config.attributes["isolated_connection"] = conn
            config.attributes["isolated_path"] = data
            command.upgrade(config, "head")
        yield target
    finally:
        admin.dispose()
        target.dispose()
        if (data / "postmaster.pid").exists():
            pg("pg_ctl", "-D", str(data), "-w", "stop", "-m", "fast")


def destination() -> None:
    ensure(not os.path.lexists(LIVE) and free(55432), "LIVE_TARGET_EXISTS")


@contextmanager
def staging_area() -> Iterator[Path]:
    # initdb drops elevated Windows privileges, so inherit the project directory ACL.
    root = STAGING.resolve() / ("drill-" + uuid4().hex)
    root.mkdir()
    try:
        yield root
    finally:
        if (
            root.resolve() == root
            and root.parent == LOCAL.resolve() / "recovery"
            and not (root / "data" / "postmaster.pid").exists()
        ):
            shutil.rmtree(root)


def release(conn: Connection, manifest: Doc, reviewed: bool) -> None:
    ensure(
        conn.exec_driver_sql("SELECT inet_server_port()").scalar_one() == PORT, "ISOLATION_DATABASE"
    )
    pending = manifest["evidence"]["pending"]
    ensure(not any(pending.values()) or reviewed, "PENDING_REVIEW_REQUIRED")
    # No previous browser decision or in-flight model request may run on behalf of an old session.
    conn.exec_driver_sql(
        "UPDATE planning_task SET review_token=NULL,review_until=NULL WHERE review_token IS NOT NULL"
    )
    if not any(pending.values()):
        return
    from app.events import emit

    for row in conn.exec_driver_sql("""UPDATE chat_turn SET status='failed',error='数据库恢复后请重新发起对话'
        WHERE status IN ('queued','streaming') RETURNING id,error"""):
        emit(conn, row.id, "turn.done", {"status": "failed", "error": row.error})
    # Snapshot may predate the POST. Without an external key even a queued job cannot safely submit.
    conn.exec_driver_sql("""UPDATE planning_job SET status='failed',error='RESTORE_REVIEW',finished_at=now(),
        lease_token=NULL,lease_until=NULL WHERE remote_url IS NOT NULL AND status IN ('queued','retry','running')""")
    conn.exec_driver_sql("""UPDATE planning_job SET check_token=NULL,check_after=now()
        WHERE check_after IS NOT NULL""")
    for table in ("planning_job", "report_job"):
        conn.exec_driver_sql(
            f"UPDATE {table} SET lease_until=now()-interval '1 second' WHERE status='running'"
        )
    # Do not repeat a paid model call based on an older snapshot.
    conn.exec_driver_sql("""UPDATE report_job j SET status='failed',error='RESTORE_REVIEW',finished_at=now(),
        lease_token=NULL,lease_until=NULL FROM report_run r WHERE r.id=j.report_id AND r.provider<>'demo'
        AND j.step='analysis' AND j.status IN ('queued','retry','running')""")
    inspect_data(conn)


def restore(path: Path, *, install: bool = False, reviewed: bool = False) -> Doc:
    if install:
        destination()
    STAGING.mkdir(parents=True, exist_ok=True)
    ensure(STAGING.resolve() == LOCAL.resolve() / "recovery", "STAGING_LINK")
    with (
        verified(path) as (archive, manifest),
        staging_area() as name,
    ):
        root = Path(name).resolve()
        with isolated(root) as target:
            with target.begin() as conn:
                verify_isolated(conn, root / "data", "forgepilot")
                import_archive(conn, archive, manifest)
            # Re-read from another connection after commit, before making the directory available.
            target.dispose()
            with target.begin() as conn:
                verify_isolated(conn, root / "data", "forgepilot")
                compare(conn, manifest)
                if install or reviewed or not any(manifest["evidence"]["pending"].values()):
                    release(conn, manifest, reviewed)
        if install:
            destination()
            staged = root / "data"
            ensure(
                staged.resolve().parent == root
                and root.parent == STAGING.resolve()
                and not (staged / "postmaster.pid").exists(),
                "STAGING_NOT_STOPPED",
            )
            staged.rename(LIVE)
    return manifest


def overview(doc: Doc) -> Doc:
    return {
        "snapshot": doc["snapshot"],
        "revision": doc["revision"],
        "tables": len(doc["tables"]),
        "rows": sum(t["rows"] for t in doc["tables"].values()),
        "plans": doc["tables"]["production_plan"]["rows"],
        "reports": doc["tables"]["report_run"]["rows"],
        "files": len(doc["evidence"]["files"]),
        "pending": doc["evidence"]["pending"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["check", "backup", "verify", "drill", "restore"])
    parser.add_argument("archive", type=Path, nargs="?")
    parser.add_argument(
        "--resume-reviewed",
        action="store_true",
        help="Allow a reviewed pending workload on a clean machine",
    )
    args = parser.parse_args()
    if args.resume_reviewed and args.action not in ("restore", "drill"):
        parser.error("Only restore and drill accept --resume-reviewed")
    ensure(database_url().host == "127.0.0.1", "LOCAL_ONLY")
    start = time.monotonic()
    report: dict[str, Any] = {"action": args.action}
    path = args.archive
    if args.action == "check":
        with engine.begin() as conn:
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            verify_target(conn)
            schema(conn)
            evidence = inspect_data(conn)
            report.update(
                files=len(evidence["files"]), pending=evidence["pending"], checks=evidence["checks"]
            )
    elif args.action == "backup":
        path, doc = backup()
        report.update(overview(doc), archive=str(path))
    else:
        if path is None:
            parser.error("Specify a .fpb archive")
        if args.action == "verify":
            with verified(path) as (_, doc):
                report.update(overview(doc))
        else:
            report.update(
                overview(
                    restore(path, install=args.action == "restore", reviewed=args.resume_reviewed)
                )
            )
            report["isolated_port"] = PORT
            report["release_checked"] = args.resume_reviewed or not any(report["pending"].values())
    print(
        json.dumps(
            {**report, "seconds": round(time.monotonic() - start, 2), "passed": True}, indent=2
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - never print DB exceptions containing row data
        code = (
            str(exc)
            if type(exc) is ValueError and str(exc).replace("_", "").isalnum()
            else type(exc).__name__
        )
        raise SystemExit(f"Recovery stopped: {code}") from None
