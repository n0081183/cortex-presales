"""Sync run + log entries on state.sqlite."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Self

from cortex_audit._base import SqliteRepository
from cortex_ir.sync import SyncLogEntry, SyncRun, SyncRunState
from cortex_ir.types import SyncRunId, utcnow


def _parse(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


class SyncLog(SqliteRepository):
    @classmethod
    def open(cls, db_path: Path, schema_sql_path: Path) -> Self:
        return cls(db_path, schema_sql_path.read_text(encoding="utf-8"))

    def start_run(self, run: SyncRun) -> SyncRun:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO sync_runs (sync_run_id, state, products_json, "
                "started_at, finished_at, documents_fetched, documents_skipped, "
                "documents_failed, error_message) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    run.sync_run_id, run.state, json.dumps(run.products),
                    run.started_at.isoformat(),
                    run.finished_at.isoformat() if run.finished_at else None,
                    run.documents_fetched, run.documents_skipped,
                    run.documents_failed, run.error_message,
                ),
            )
        return run

    def append_entry(self, entry: SyncLogEntry) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO sync_log_entries (sync_run_id, publication_id, state, "
                "bytes, duration_ms, error_message, logged_at) VALUES (?,?,?,?,?,?,?)",
                (
                    entry.sync_run_id, entry.publication_id, entry.state,
                    entry.bytes, entry.duration_ms, entry.error_message,
                    entry.logged_at.isoformat(),
                ),
            )

    def finish_run(
        self, sync_run_id: SyncRunId, state: SyncRunState,
        fetched: int, skipped: int, failed: int,
        error_message: str | None = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE sync_runs SET state = ?, finished_at = ?, "
                "documents_fetched = ?, documents_skipped = ?, "
                "documents_failed = ?, error_message = ? WHERE sync_run_id = ?",
                (state, utcnow().isoformat(), fetched, skipped, failed,
                 error_message, sync_run_id),
            )

    def get_run(self, sync_run_id: SyncRunId) -> SyncRun | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sync_runs WHERE sync_run_id = ?",
                (sync_run_id,),
            ).fetchone()
        if not row:
            return None
        return SyncRun(
            sync_run_id=row["sync_run_id"],
            state=row["state"],
            products=json.loads(row["products_json"]),
            started_at=_parse(row["started_at"]),
            finished_at=_parse(row["finished_at"]),
            documents_fetched=row["documents_fetched"],
            documents_skipped=row["documents_skipped"],
            documents_failed=row["documents_failed"],
            error_message=row["error_message"],
        )
