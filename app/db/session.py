"""SQLAlchemy engines and sessions for SQLite.

Two engines per database file share one connection pool:
  * read engine  - transactions start with a plain BEGIN (readers never block in WAL mode);
  * write engine - transactions start with BEGIN IMMEDIATE, taking the write lock up front, so
                   a read-then-write unit of work (the Saga) can never hit a lock upgrade error.
"""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session

_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
    "PRAGMA synchronous=NORMAL",
)
_POOL_SIZE = 32  # >= the default to_thread executor size, so a worker never waits on the pool
_engines: dict[str, tuple[Engine, Engine]] = {}
_lock = threading.Lock()


def _build(path: str) -> tuple[Engine, Engine]:
    engine = create_engine(
        f"sqlite:///{path}",
        pool_size=_POOL_SIZE,
        max_overflow=0,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: sqlite3.Connection, _record) -> None:
        dbapi_conn.isolation_level = None  # we emit BEGIN ourselves (see _on_begin)
        for pragma in _PRAGMAS:
            dbapi_conn.execute(pragma)

    @event.listens_for(engine, "begin")
    def _on_begin(conn) -> None:
        immediate = conn.get_execution_options().get("immediate", False)
        conn.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")

    return engine, engine.execution_options(immediate=True)


def get_engine(path: str, write: bool = False) -> Engine:
    entry = _engines.get(path)
    if entry is None:
        with _lock:
            entry = _engines.get(path)
            if entry is None:
                entry = _engines[path] = _build(path)
    return entry[1] if write else entry[0]


@contextmanager
def session_scope(path: str, write: bool = False) -> Iterator[Session]:
    """A unit of work. Writes commit on success and roll back on error; reads just end."""
    session = Session(get_engine(path, write), expire_on_commit=False)
    try:
        yield session
        if write:
            session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def close_all(path: str) -> None:
    """Dispose the pool for `path`, closing every connection (new ones open lazily)."""
    with _lock:
        entry = _engines.pop(path, None)
    if entry:
        entry[0].dispose()
