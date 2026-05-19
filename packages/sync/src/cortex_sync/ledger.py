"""Sync ledger: SQLite-backed persistence of all SYNC operations.

The ledger is the authoritative source of "what's been fetched, parsed,
built, packaged, imported, and which bundle is active". Mirrors a
journal-then-commit pattern: every long operation registers a 'started'
row up front, then updates to 'succeeded' or 'failed' on completion.
This lets `cortex sync status` recover after a hard kill.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from types import TracebackType
from typing import Iterator, Self

from cortex_ir.types import utcnow

from cortex_sync.ir import (
    ActiveSwitchRecord, ArtifactRecord, BundleProvenance, DiffSummary,
    ParsedSnapshot, RawSnapshot, SourceDefinition, SyncRunRecord,
)


SCHEMA_VERSION = 1


def _read_schema() -> str:
    return (files("cortex_sync").joinpath("schema/sync.sql")
            .read_text(encoding="utf-8"))


def _new_run_id() -> str:
    return f"run_{uuid.uuid4().hex[:16]}"


class SyncLedger:
    """Open with `SyncLedger.open(path)`. Use as a context manager."""

    def __init__(self, conn: sqlite3.Connection, path: Path):
        self._conn = conn
        self.path = path

    @classmethod
    def open(cls, path: Path) -> Self:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        conn.executescript(_read_schema())
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='version'"
        ).fetchone()
        if row is None or int(row["value"]) != SCHEMA_VERSION:
            raise RuntimeError(
                f"sync schema version mismatch at {path}: "
                f"got {row['value'] if row else 'none'}, "
                f"expected {SCHEMA_VERSION}"
            )
        return cls(conn, path)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None,
        exc: BaseException | None, tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    # ─── Sources ──────────────────────────────────────────────────

    def register_source(self, src: SourceDefinition) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO sources "
                "(source_id, label, base_url, fetcher_kind, enabled, "
                "registered_at, options_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (src.source_id, src.label, src.base_url, src.fetcher_kind,
                 1 if src.enabled else 0, utcnow().isoformat(),
                 json.dumps(src.options) if src.options else None),
            )

    def list_sources(self) -> list[SourceDefinition]:
        rows = self._conn.execute(
            "SELECT * FROM sources ORDER BY source_id"
        ).fetchall()
        return [self._source_row(r) for r in rows]

    def get_source(self, source_id: str) -> SourceDefinition | None:
        r = self._conn.execute(
            "SELECT * FROM sources WHERE source_id = ?", (source_id,),
        ).fetchone()
        return self._source_row(r) if r else None

    @staticmethod
    def _source_row(r) -> SourceDefinition:
        opts = json.loads(r["options_json"]) if r["options_json"] else {}
        return SourceDefinition(
            source_id=r["source_id"], label=r["label"],
            base_url=r["base_url"], fetcher_kind=r["fetcher_kind"],
            enabled=bool(r["enabled"]), options=opts,
        )

    # ─── Run journaling ───────────────────────────────────────────

    @contextmanager
    def run(
        self, action: str, source_id: str | None = None,
        payload: dict | None = None,
    ) -> Iterator[str]:
        """Context manager that journals a run.

        Yields the new run_id. On exit:
          - normal exit: marks 'succeeded'
          - exception:   marks 'failed' with the exception repr

        Idempotency is the caller's responsibility: pre-check whether
        the work is already done (e.g. parsed_snapshot exists) and
        skip if so.
        """
        run_id = _new_run_id()
        started = utcnow().isoformat()
        with self._conn:
            self._conn.execute(
                "INSERT INTO sync_runs (run_id, source_id, action, "
                "status, started_at, payload_json) VALUES "
                "(?, ?, ?, 'started', ?, ?)",
                (run_id, source_id, action, started,
                 json.dumps(payload) if payload else None),
            )
        try:
            yield run_id
        except BaseException as exc:
            with self._conn:
                self._conn.execute(
                    "UPDATE sync_runs SET status='failed', "
                    "finished_at=?, error_msg=? WHERE run_id=?",
                    (utcnow().isoformat(), repr(exc), run_id),
                )
            raise
        with self._conn:
            self._conn.execute(
                "UPDATE sync_runs SET status='succeeded', "
                "finished_at=? WHERE run_id=?",
                (utcnow().isoformat(), run_id),
            )

    def skip_run(
        self, action: str, source_id: str | None,
        payload: dict | None = None,
    ) -> str:
        """Record a skipped (no-op) run for audit. Returns the run_id."""
        run_id = _new_run_id()
        now = utcnow().isoformat()
        with self._conn:
            self._conn.execute(
                "INSERT INTO sync_runs (run_id, source_id, action, status,"
                " started_at, finished_at, payload_json) VALUES "
                "(?, ?, ?, 'skipped', ?, ?, ?)",
                (run_id, source_id, action, now, now,
                 json.dumps(payload) if payload else None),
            )
        return run_id

    def update_run_payload(self, run_id: str, payload: dict) -> None:
        """Update the payload_json of an in-flight run.

        Used by the streaming fetcher to surface per-document progress
        as the binary emits events. Writes overwrite (not merge) — the
        caller is responsible for any accumulation.
        """
        with self._conn:
            self._conn.execute(
                "UPDATE sync_runs SET payload_json=? WHERE run_id=?",
                (json.dumps(payload), run_id),
            )

    def recent_runs(self, n: int = 20) -> list[SyncRunRecord]:
        rows = self._conn.execute(
            "SELECT * FROM sync_runs ORDER BY started_at DESC LIMIT ?",
            (n,),
        ).fetchall()
        return [self._run_record(r) for r in rows]

    @staticmethod
    def _run_record(r) -> SyncRunRecord:
        return SyncRunRecord(
            run_id=r["run_id"], source_id=r["source_id"],
            action=r["action"], status=r["status"],
            started_at=datetime.fromisoformat(r["started_at"]),
            finished_at=(
                datetime.fromisoformat(r["finished_at"])
                if r["finished_at"] else None
            ),
            error_msg=r["error_msg"], payload_json=r["payload_json"],
        )

    # ─── Snapshots / bundles / artifacts ──────────────────────────

    def record_raw_snapshot(self, snap: RawSnapshot) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO raw_snapshots (snapshot_id, "
                "source_id, fetched_at, document_count, content_sha256, "
                "storage_path, sync_log_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (snap.snapshot_id, snap.source_id,
                 snap.fetched_at.isoformat(), len(snap.documents),
                 snap.content_sha256, snap.storage_path,
                 snap.sync_log_path),
            )

    def get_raw_snapshot(self, snapshot_id: str) -> dict | None:
        r = self._conn.execute(
            "SELECT * FROM raw_snapshots WHERE snapshot_id=?",
            (snapshot_id,),
        ).fetchone()
        return dict(r) if r else None

    def latest_raw_snapshot_for_source(self, source_id: str) -> str | None:
        r = self._conn.execute(
            "SELECT snapshot_id FROM raw_snapshots WHERE source_id=? "
            "ORDER BY fetched_at DESC LIMIT 1",
            (source_id,),
        ).fetchone()
        return r["snapshot_id"] if r else None

    def record_parsed_snapshot(self, parsed: ParsedSnapshot) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO parsed_snapshots (parsed_id, "
                "raw_snapshot_id, parser_version, chunk_count, "
                "content_sha256, storage_path, parsed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (parsed.parsed_id, parsed.raw_snapshot_id,
                 parsed.parser_version, parsed.chunk_count,
                 parsed.content_sha256, parsed.storage_path,
                 parsed.parsed_at.isoformat()),
            )

    def get_parsed_snapshot(self, parsed_id: str) -> dict | None:
        r = self._conn.execute(
            "SELECT * FROM parsed_snapshots WHERE parsed_id=?",
            (parsed_id,),
        ).fetchone()
        return dict(r) if r else None

    def latest_parsed_for_raw(self, raw_snapshot_id: str) -> str | None:
        r = self._conn.execute(
            "SELECT parsed_id FROM parsed_snapshots "
            "WHERE raw_snapshot_id=? ORDER BY parsed_at DESC LIMIT 1",
            (raw_snapshot_id,),
        ).fetchone()
        return r["parsed_id"] if r else None

    def record_diff(self, diff: DiffSummary) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO diffs (diff_id, new_parsed_id, "
                "old_parsed_id, additions, removals, modifications, "
                "report_path, computed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (diff.diff_id, diff.new_parsed_id, diff.old_parsed_id,
                 diff.additions, diff.removals, diff.modifications,
                 diff.report_path, diff.computed_at.isoformat()),
            )

    def get_diff_by_id(self, diff_id: str) -> dict | None:
        r = self._conn.execute(
            "SELECT * FROM diffs WHERE diff_id=?", (diff_id,),
        ).fetchone()
        return dict(r) if r else None

    def record_bundle(
        self, bundle_id: str, parsed_id: str, diff_id: str | None,
        builder_kind: str, builder_run_id: str,
        embedding_model_id: str, embedding_model_sha: str,
        chunk_count: int, document_count: int,
        bundle_sha256: str, storage_path: str,
    ) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO built_bundles "
                "(bundle_id, parsed_id, diff_id, builder_kind, "
                "builder_run_id, embedding_model_id, embedding_model_sha,"
                " chunk_count, document_count, bundle_sha256, "
                "storage_path, built_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (bundle_id, parsed_id, diff_id, builder_kind,
                 builder_run_id, embedding_model_id, embedding_model_sha,
                 chunk_count, document_count, bundle_sha256,
                 storage_path, utcnow().isoformat()),
            )

    def get_bundle(self, bundle_id: str) -> dict | None:
        r = self._conn.execute(
            "SELECT * FROM built_bundles WHERE bundle_id=?", (bundle_id,),
        ).fetchone()
        return dict(r) if r else None

    def list_bundles(self) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM built_bundles ORDER BY built_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def record_artifact(self, art: ArtifactRecord) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO artifacts (artifact_id, "
                "bundle_id, storage_path, content_sha256, size_bytes, "
                "packaged_at) VALUES (?, ?, ?, ?, ?, ?)",
                (art.artifact_id, art.bundle_id, art.storage_path,
                 art.content_sha256, art.size_bytes,
                 art.packaged_at.isoformat()),
            )

    def get_artifact(self, artifact_id: str) -> dict | None:
        r = self._conn.execute(
            "SELECT * FROM artifacts WHERE artifact_id=?", (artifact_id,),
        ).fetchone()
        return dict(r) if r else None

    def list_artifacts(self) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM artifacts ORDER BY packaged_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    # ─── Active history / rollback ────────────────────────────────

    def record_active_switch(
        self, bundle_id: str, reason: str,
    ) -> ActiveSwitchRecord:
        now = utcnow()
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO active_history (bundle_id, switched_at, "
                "reason) VALUES (?, ?, ?)",
                (bundle_id, now.isoformat(), reason),
            )
            new_id = cur.lastrowid
        return ActiveSwitchRecord(
            id=new_id, bundle_id=bundle_id, switched_at=now,
            reason=reason,  # type: ignore[arg-type]
        )

    def current_active(self) -> ActiveSwitchRecord | None:
        r = self._conn.execute(
            "SELECT * FROM active_history ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if r is None:
            return None
        return ActiveSwitchRecord(
            id=r["id"], bundle_id=r["bundle_id"],
            switched_at=datetime.fromisoformat(r["switched_at"]),
            reason=r["reason"],
        )

    def previous_active(self) -> ActiveSwitchRecord | None:
        """The active bundle BEFORE the most recent switch — i.e. the
        rollback target."""
        rows = self._conn.execute(
            "SELECT * FROM active_history ORDER BY id DESC LIMIT 2"
        ).fetchall()
        if len(rows) < 2:
            return None
        r = rows[1]
        return ActiveSwitchRecord(
            id=r["id"], bundle_id=r["bundle_id"],
            switched_at=datetime.fromisoformat(r["switched_at"]),
            reason=r["reason"],
        )

    def active_history(self, limit: int = 20) -> list[ActiveSwitchRecord]:
        rows = self._conn.execute(
            "SELECT * FROM active_history ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [ActiveSwitchRecord(
            id=r["id"], bundle_id=r["bundle_id"],
            switched_at=datetime.fromisoformat(r["switched_at"]),
            reason=r["reason"],
        ) for r in rows]
