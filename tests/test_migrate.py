import shutil
import sqlite3

import pytest

from app.db.connection import connect
from app.db.migrate import MIGRATIONS_DIR, MigrationError, migrate, status

TABLES = {
    "dealerships",
    "service_types",
    "service_bays",
    "technicians",
    "technician_shifts",
    "appointments",
    "schema_migrations",
}


def test_fresh_db_reaches_latest_and_second_run_is_noop(db_path):
    assert migrate(db_path) == ["0001", "0002"]
    assert migrate(db_path) == []
    conn = connect(db_path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert TABLES <= names
    idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_appt_bay_time", "idx_appt_tech_time", "idx_shifts_tech_time"} <= idx
    applied, pending = status(conn)
    assert applied == ["0001", "0002"] and pending == []


def _copy_dir(tmp_path):
    d = tmp_path / "migs"
    shutil.copytree(MIGRATIONS_DIR, d)
    return d


def test_modified_applied_file_is_rejected(db_path, tmp_path):
    d = _copy_dir(tmp_path)
    migrate(db_path, d)
    (d / "0002_indexes.sql").write_text("-- tampered\n")
    with pytest.raises(MigrationError, match="checksum"):
        migrate(db_path, d)


def test_failing_migration_leaves_no_partial_changes(db_path, tmp_path):
    d = _copy_dir(tmp_path)
    (d / "0003_bad.sql").write_text("CREATE TABLE half (id TEXT);\nINSERT INTO nope VALUES (1);")
    with pytest.raises(MigrationError):
        migrate(db_path, d)
    conn = connect(db_path)
    assert conn.execute("SELECT name FROM sqlite_master WHERE name='half'").fetchone() is None
    assert conn.execute("SELECT 1 FROM schema_migrations WHERE version='0003'").fetchone() is None
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 2


def test_numbering_gap_is_rejected(db_path, tmp_path):
    d = _copy_dir(tmp_path)
    (d / "0004_gap.sql").write_text("SELECT 1;")
    with pytest.raises(MigrationError, match="gap"):
        migrate(db_path, d)


def test_connection_pragmas(db_path):
    migrate(db_path)
    conn = connect(db_path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert isinstance(conn, sqlite3.Connection)
