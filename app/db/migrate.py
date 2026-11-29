"""Forward-only SQL migration runner with checksums."""

import argparse
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.db.connection import connect

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")


class MigrationError(Exception):
    pass


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    sql: str
    checksum: str


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    found: list[Migration] = []
    for f in sorted(directory.glob("*.sql")):
        m = _NAME_RE.match(f.name)
        if not m:
            raise MigrationError(f"bad migration file name: {f.name}")
        sql = f.read_text(encoding="utf-8")
        found.append(Migration(m[1], m[2], sql, hashlib.sha256(sql.encode()).hexdigest()))
    for expected, mig in enumerate(found, start=1):
        if int(mig.version) != expected:
            raise MigrationError(f"gap or duplicate in migration numbering at {mig.version}")
    return found


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version TEXT PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, "
        "applied_at TEXT NOT NULL)"
    )


def status(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR):
    """Returns (applied, pending); verifies checksums of applied files."""
    _ensure_table(conn)
    files = discover(directory)
    by_version = {m.version: m for m in files}
    applied = conn.execute("SELECT version, checksum FROM schema_migrations ORDER BY version")
    applied_versions = []
    for row in applied.fetchall():
        mig = by_version.get(row["version"])
        if mig is None:
            raise MigrationError(f"applied migration {row['version']} has no file")
        if mig.checksum != row["checksum"]:
            raise MigrationError(f"checksum mismatch for applied migration {row['version']}")
        applied_versions.append(row["version"])
    pending = [m for m in files if m.version not in set(applied_versions)]
    return applied_versions, pending


def migrate(path: str, directory: Path = MIGRATIONS_DIR) -> list[str]:
    conn = connect(path)
    try:
        _, pending = status(conn, directory)
        done = []
        for mig in pending:
            now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            record = (
                "INSERT INTO schema_migrations(version, name, checksum, applied_at) "
                f"VALUES ('{mig.version}', '{mig.name}', '{mig.checksum}', '{now}');"
            )
            try:
                conn.executescript(f"BEGIN IMMEDIATE;\n{mig.sql}\n{record}\nCOMMIT;")
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.OperationalError:
                    pass
                raise MigrationError(f"migration {mig.version} failed: {exc}") from exc
            done.append(mig.version)
        return done
    finally:
        conn.close()


def main() -> None:
    from app.config import Settings

    p = argparse.ArgumentParser()
    p.add_argument("--db", default=Settings().database_path)
    p.add_argument("--status", action="store_true")
    args = p.parse_args()
    if args.status:
        conn = connect(args.db)
        applied, pending = status(conn)
        conn.close()
        print("applied:", ", ".join(applied) or "-")
        print("pending:", ", ".join(m.version + "_" + m.name for m in pending) or "-")
    else:
        done = migrate(args.db)
        print("applied:", ", ".join(done) if done else "nothing to do")


if __name__ == "__main__":
    main()
