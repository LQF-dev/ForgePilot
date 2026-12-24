"""F12: never destroy a live cluster to exercise a failure."""

from io import BytesIO
from zipfile import BadZipFile

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import text
from test_navigation import login
from test_planning_jobs import batch  # noqa: F401
from test_reports import confirm
from test_task_store import comparison

from app import archive, recovery
from app.consistency import inspect_data, validate_file
from app.db import engine


def test_archive_integrity():
    data = b"private sample" * 200000
    buf = BytesIO()
    archive.seal(BytesIO(data), buf, b"a" * 32)
    blob = buf.getvalue()
    assert b"private sample" not in blob
    plain = BytesIO()
    archive.unseal(BytesIO(blob), plain, b"a" * 32)
    assert plain.read() == data
    for changed, secret in [
        (blob[:-2], b"a" * 32),
        (blob, b"b" * 32),
        (blob[:29] + bytes([blob[29] ^ 1]) + blob[30:], b"a" * 32),
    ]:
        with pytest.raises(InvalidTag):
            archive.unseal(BytesIO(changed), BytesIO(), secret)


def test_missing_key_does_not_replace_existing_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "BACKUPS", tmp_path)
    monkeypatch.setattr(archive, "KEY", tmp_path / "recovery.key")
    (tmp_path / "existing.fpb").touch()
    with pytest.raises(ValueError, match="KEY_MISSING"):
        archive.key(create=True)
    assert not archive.KEY.exists()


def test_refuse_existing_cluster(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery, "LIVE", tmp_path)
    with pytest.raises(ValueError, match="LIVE_TARGET_EXISTS"):
        recovery.restore(tmp_path / "missing.fpb", install=True)


def test_file_formats():
    with pytest.raises(ValueError, match="PDF_FORMAT"):
        validate_file("pdf", b"%PDF-1.7 truncated")
    with pytest.raises(BadZipFile):
        validate_file("xlsx", b"PK damaged")


def test_partial_plan_and_pointer(turn):
    api = login(turn)
    task = comparison(api, turn)
    confirm(api, task, turn)
    with engine.connect() as conn:
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        inspect_data(conn)
        with conn.begin_nested() as nested:
            conn.execute(
                text("UPDATE production_plan SET current_plan=false WHERE task_id=:t"),
                {"t": task["id"]},
            )
            with pytest.raises(ValueError, match="MONTH_POINTER"):
                inspect_data(conn)
            nested.rollback()
        conn.execute(text("UPDATE planning_task SET labels='{}' WHERE id=:t"), {"t": task["id"]})
        with pytest.raises(ValueError, match="TASK_HISTORY"):
            inspect_data(conn)


def test_unfinished_job(batch):  # noqa: F811
    tid, store = batch
    assert inspect_data(store.conn)["pending"]["strategies"] >= 3
    store.conn.execute(text("DELETE FROM planning_job WHERE task_id=:t AND ordinal=1"), {"t": tid})
    with pytest.raises(ValueError, match="PENDING_STRATEGIES"):
        inspect_data(store.conn)
