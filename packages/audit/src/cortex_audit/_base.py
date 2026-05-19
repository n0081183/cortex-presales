"""SQLite repository base with PRAGMA hardening and explicit transactions.

NOTE: This module is imported cross-package (cortex_corpus uses it). The
leading underscore is a known wart — see review weakness W1. Will be
renamed to sqlite_base.py and re-exported publicly in the foundation
fix-up pass.
"""
from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from cortex_ir.types import utcnow


class SqliteRepository:
    """Thread-safe SQLite wrapper. Subclasses provide schema SQL."""

    SCHEMA_VERSION = 1

    def __init__(self, db_path: Path, schema_sql: str) -> None:
        self._db_path = Path(db_path)
        self._schema_sql = schema_sql
        self._lock = threading.RLock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _initialise(self) -> None:
        with self.connect() as conn:
            conn.executescript(self._schema_sql)
            row = conn.execute("SELECT 1 FROM schema_meta WHERE id = 1").fetchone()
            if row is None:
                now = utcnow().isoformat()
                conn.execute(
                    "INSERT INTO schema_meta (id, schema_version, created_at, updated_at) "
                    "VALUES (1, ?, ?, ?)",
                    (self.SCHEMA_VERSION, now, now),
                )

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(
                self._db_path,
                isolation_level=None,
                detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
                check_same_thread=False,
            )
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                conn.execute("PRAGMA busy_timeout = 5000")
                yield conn
            finally:
                conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
