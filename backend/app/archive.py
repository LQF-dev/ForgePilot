"""Encrypted logical snapshots, never executable SQL or filesystem paths from an archive."""

import hashlib
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any, BinaryIO, cast
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

from app.consistency import Doc, ensure, inspect_data
from app.db import engine, verify_target

LOCAL = Path(__file__).resolve().parents[2] / ".local"
BACKUPS = LOCAL / "backups"
KEY = LOCAL / "recovery.key"
MAGIC = b"ForgePilot-1\0"
REVISION = "0014"
CHUNK = 1024 * 1024
TABLES = [
    "workspace",
    "workspace_role",
    "chat_user",
    "conversation",
    "chat_turn",
    "turn_event",
    "production_demand",
    "production_capacity",
    "working_calendar",
    "product_priority",
    "input_draft",
    "input_version",
    "planning_input",
    "planning_task",
    "planning_conversation",
    "planning_history",
    "planning_candidate",
    "planning_command",
    "planning_outbox",
    "production_plan",
    "planning_job",
    "report_run",
    "report_job",
    "audit_event",
    "runtime_request",
]
SKIP = {"worker_heartbeat", "chat_session", "alembic_version"}


def key(create: bool = False) -> bytes:
    if create and not KEY.exists():
        ensure(not any(BACKUPS.glob("*.fpb")), "KEY_MISSING")
        with KEY.open("xb") as out:
            KEY.chmod(0o600)
            out.write(os.urandom(32))
            out.flush()
            os.fsync(out.fileno())
    raw = KEY.read_bytes()
    ensure(len(raw) == 32, "INVALID_KEY")
    return raw


def seal(source: BinaryIO, target: BinaryIO, secret: bytes) -> None:
    nonce = os.urandom(12)
    writer = Cipher(algorithms.AES(secret), modes.GCM(nonce)).encryptor()
    writer.authenticate_additional_data(MAGIC)
    target.write(MAGIC + nonce)
    source.seek(0)
    while block := source.read(CHUNK):
        target.write(writer.update(block))
    target.write(writer.finalize() + writer.tag)


def unseal(source: BinaryIO, target: BinaryIO, secret: bytes) -> None:
    ensure(source.read(len(MAGIC)) == MAGIC, "INVALID_HEADER")
    nonce = source.read(12)
    offset = source.tell()
    length = source.seek(-16, 2) - offset
    ensure(length > 0, "TRUNCATED")
    reader = Cipher(algorithms.AES(secret), modes.GCM(nonce, source.read(16))).decryptor()
    reader.authenticate_additional_data(MAGIC)
    source.seek(offset)
    while length:
        chunk = source.read(min(length, CHUNK))
        ensure(bool(chunk), "TRUNCATED")
        target.write(reader.update(chunk))
        length -= len(chunk)
    target.write(reader.finalize())
    target.seek(0)


def schema(conn: Connection) -> None:
    conn.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
    conn.exec_driver_sql("SET LOCAL DateStyle='ISO, YMD'")
    conn.exec_driver_sql("SET LOCAL bytea_output='hex'")
    ensure(
        conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == REVISION,
        "SCHEMA_VERSION",
    )
    ensure(
        set(inspect(conn).get_table_names(schema="public")) == set(TABLES) | SKIP, "SCHEMA_TABLES"
    )


def copy_stats(conn: Connection, table: str, dest: BinaryIO | None = None) -> Doc:
    pk = inspect(conn).get_pk_constraint(table)["constrained_columns"]
    ensure(table in TABLES and bool(pk), "PRIMARY_KEY")
    order = ",".join(conn.dialect.identifier_preparer.quote(k) for k in pk)
    digest = hashlib.sha256()
    rows = 0
    driver: Any = conn.connection.driver_connection
    with (
        driver.cursor() as cursor,
        cursor.copy(f"COPY (SELECT * FROM public.{table} ORDER BY {order}) TO STDOUT") as stream,
    ):
        for block in stream:
            digest.update(block)
            rows += 1
            if dest:
                dest.write(block)
    return {"rows": rows, "sha256": digest.hexdigest()}


def snapshot(conn: Connection, archive: ZipFile) -> Doc:
    schema(conn)
    evidence = inspect_data(conn)
    tables = {}
    for name in TABLES:
        with archive.open(name, "w", force_zip64=True) as out:
            tables[name] = copy_stats(conn, name, cast(BinaryIO, out))
    manifest = {
        "project": "ForgePilot",
        "revision": REVISION,
        "snapshot": conn.exec_driver_sql("SELECT transaction_timestamp()").scalar_one().isoformat(),
        "tables": tables,
        "evidence": evidence,
    }
    archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True))
    return manifest


def backup() -> tuple[Path, Doc]:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    label = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:10]
    path = BACKUPS / (label + ".fpb")
    partial = path.with_suffix(".partial")
    secret = key(create=True)
    try:
        with TemporaryFile(dir=BACKUPS) as buf:
            with engine.begin() as conn, ZipFile(buf, "w", ZIP_DEFLATED) as archive:
                conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                verify_target(conn)
                manifest = snapshot(conn, archive)
            with partial.open("xb") as out:
                seal(cast(BinaryIO, buf), out, secret)
                out.flush()
                os.fsync(out.fileno())
        with verified(partial):
            pass
        partial.rename(path)
    finally:
        partial.unlink(missing_ok=True)
    return path, manifest


@contextmanager
def verified(path: Path) -> Iterator[tuple[ZipFile, Doc]]:
    with TemporaryFile(dir=LOCAL) as buf:
        with path.open("rb") as source:
            unseal(source, cast(BinaryIO, buf), key())
        with ZipFile(buf) as archive:
            ensure(
                sorted(archive.namelist()) == sorted([*TABLES, "manifest.json"]), "ARCHIVE_MEMBERS"
            )
            doc = json.loads(archive.read("manifest.json"))
            ensure(
                doc["project"] == "ForgePilot"
                and doc["revision"] == REVISION
                and set(doc["tables"]) == set(TABLES),
                "ARCHIVE_VERSION",
            )
            for name in TABLES:
                with archive.open(name) as file:
                    digest = hashlib.file_digest(cast(Any, file), "sha256").hexdigest()
                ensure(digest == doc["tables"][name]["sha256"], "HASH_" + name)
            yield archive, doc


def import_archive(conn: Connection, archive: ZipFile, manifest: Doc) -> None:
    schema(conn)
    for name in TABLES:
        ensure(
            conn.exec_driver_sql(f"SELECT 1 FROM public.{name} LIMIT 1").first() is None,
            "NONEMPTY_TARGET",
        )
    # Disable only business event triggers, keeping FK and constraint checks active.
    hooks = ("input_draft", "planning_history", "report_job", "chat_turn")
    for name in hooks:
        conn.exec_driver_sql(f"ALTER TABLE {name} DISABLE TRIGGER audit_{name}")
    driver: Any = conn.connection.driver_connection
    for name in TABLES:
        with (
            archive.open(name) as src,
            driver.cursor() as cursor,
            cursor.copy(f"COPY public.{name} FROM STDIN") as stream,
        ):
            while block := src.read(CHUNK):
                stream.write(block)
    for name in hooks:
        conn.exec_driver_sql(f"ALTER TABLE {name} ENABLE TRIGGER audit_{name}")
    conn.exec_driver_sql(
        """SELECT setval(pg_get_serial_sequence('audit_event','id'),coalesce(max(id),1),max(id) IS NOT NULL) FROM audit_event"""
    )
    compare(conn, manifest)


def compare(conn: Connection, manifest: Doc) -> None:
    schema(conn)
    for name in TABLES:
        ensure(copy_stats(conn, name) == manifest["tables"][name], "RESTORE_" + name)
    ensure(
        conn.exec_driver_sql("SELECT count(*) FROM chat_session").scalar_one() == 0,
        "SESSION_REPLAY",
    )
    ensure(
        conn.exec_driver_sql("SELECT count(*) FROM worker_heartbeat").scalar_one() == 0,
        "STALE_WORKER",
    )
    current = inspect_data(conn)
    for field in ("files", "pending"):
        ensure(current[field] == manifest["evidence"][field], "RESTORE_" + field.upper())
