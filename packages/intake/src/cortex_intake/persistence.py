"""BATCH mode persistence on SQLite.

A `BatchStore` is a thin wrapper around the batch.sqlite file. It
holds:

  - one Batch row per imported document
  - one Requirement row per extracted ExtractedRequirement (with both
    original_text and (possibly edited) text for diff display)
  - one VerifyResult row per requirement that has been run through
    the VerifyEngine

The store is the only mutator of the file; calling code never touches
SQL directly. All writes happen inside transactions.

State machine for a Batch:

    extracted    initial state after parse + classify
       │
       ▼
    reviewed     after the user opens preview/edit (set explicitly
       │         via `mark_reviewed`)
       ▼
    verified     after batch_run() persists verify_results for every
       │         non-excluded requirement
       ▼
    exported     after the user generates the markdown report
                 (set by render_markdown_report on success)

States advance only forward in normal use. Re-running a verified
batch re-uses the same state but updates the verify_results in place.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from cortex_intake.ir import (
    ExtractedRequirement, ParsedDocument, RequirementKind, SourceLocation,
)

SCHEMA_VERSION = 2
"""
v1 — initial batch / requirements / verify_results schema.
v2 — Wave E item 1: `requirements.local_context_scope_json` column
     (default '[]'). Old v1 stores are migrated on open via
     ALTER TABLE; the column defaults preserve prior behaviour.
"""
SCHEMA_FILE = Path(__file__).resolve().parent / "schema" / "batch.sql"


BatchStatus = Literal["extracted", "reviewed", "verified", "exported"]


class BatchSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: str
    document_id: str
    source_filename: str
    source_format: Literal["pdf", "docx"]
    status: BatchStatus
    page_count: int | None
    used_ocr: bool
    warnings: list[str]
    created_at: datetime
    updated_at: datetime


class BatchVerifyResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_id: str
    batch_id: str
    run_id: str
    support_kind: str
    confidence: float
    inconclusive_reason: str | None = None
    answer_text: str
    markdown: str = ""
    citations: list[dict] = Field(default_factory=list)
    requires_dc_review: bool
    completed_at: datetime


# ─── Store ─────────────────────────────────────────────────────────


class BatchStore:
    """Persistent batch state on SQLite."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    @classmethod
    def open(cls, db_path: Path) -> Self:
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        # Idempotent schema_meta init.
        now = _utc_iso()
        conn.execute(
            "INSERT OR IGNORE INTO schema_meta (id, schema_version, created_at) "
            "VALUES (1, ?, ?)",
            (SCHEMA_VERSION, now),
        )
        cls._migrate(conn)
        return cls(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Run schema migrations forward to SCHEMA_VERSION.

        Each migration is idempotent: it checks the live schema before
        applying. SQLite's ALTER TABLE doesn't support IF NOT EXISTS
        on columns, so we introspect `PRAGMA table_info`.
        """
        # v1 → v2: add requirements.local_context_scope_json
        cols = {row["name"] for row in conn.execute(
            "PRAGMA table_info(requirements)").fetchall()}
        if "local_context_scope_json" not in cols:
            conn.execute(
                "ALTER TABLE requirements "
                "ADD COLUMN local_context_scope_json TEXT NOT NULL DEFAULT '[]'"
            )
        # Stamp schema_meta forward.
        conn.execute(
            "UPDATE schema_meta SET schema_version = ? WHERE id = 1 "
            "AND schema_version < ?",
            (SCHEMA_VERSION, SCHEMA_VERSION),
        )

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *a) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN")
        try:
            yield self._conn
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    # ─── Batch creation ──────────────────────────────────────────

    def create_batch(
        self,
        parsed: ParsedDocument,
        requirements: list[ExtractedRequirement],
    ) -> str:
        """Create a new batch from a parsed document and its
        extracted requirements. Returns the batch_id."""
        batch_id = "batch_" + uuid.uuid4().hex[:16]
        now = _utc_iso()
        with self._tx() as c:
            c.execute(
                "INSERT INTO batches (batch_id, document_id, source_filename, "
                "source_format, parsed_at, created_at, updated_at, status, "
                "warnings_json, page_count, used_ocr) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    batch_id, parsed.document_id, parsed.source_filename,
                    parsed.source_format,
                    parsed.parsed_at.isoformat(),
                    now, now, "extracted",
                    json.dumps(parsed.warnings),
                    parsed.page_count,
                    1 if parsed.used_ocr else 0,
                ),
            )
            for pos, r in enumerate(requirements):
                c.execute(
                    "INSERT INTO requirements (requirement_id, batch_id, text, "
                    "original_text, classification, original_classification, "
                    "classification_confidence, classification_reasons, "
                    "source_json, parent_block_id, language, "
                    "is_compound_split, user_edited, user_excluded, position, "
                    "local_context_scope_json) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        r.requirement_id, batch_id, r.text, r.text,
                        r.classification, r.classification,
                        r.classification_confidence,
                        json.dumps(r.classification_reasons),
                        r.source.model_dump_json(),
                        r.parent_block_id, r.language,
                        1 if r.is_compound_split else 0, 0, 0, pos,
                        json.dumps(r.local_context_scope),
                    ),
                )
        return batch_id

    # ─── Read helpers ────────────────────────────────────────────

    def get_batch(self, batch_id: str) -> BatchSummary | None:
        row = self._conn.execute(
            "SELECT * FROM batches WHERE batch_id = ?", (batch_id,),
        ).fetchone()
        if row is None:
            return None
        return BatchSummary(
            batch_id=row["batch_id"],
            document_id=row["document_id"],
            source_filename=row["source_filename"],
            source_format=row["source_format"],
            status=row["status"],
            page_count=row["page_count"],
            used_ocr=bool(row["used_ocr"]),
            warnings=json.loads(row["warnings_json"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def list_batches(self) -> list[BatchSummary]:
        rows = self._conn.execute(
            "SELECT batch_id FROM batches ORDER BY created_at DESC"
        ).fetchall()
        out: list[BatchSummary] = []
        for r in rows:
            summary = self.get_batch(r["batch_id"])
            if summary is not None:
                out.append(summary)
        return out

    def list_requirements(
        self, batch_id: str, *,
        classification: RequirementKind | None = None,
        include_excluded: bool = True,
    ) -> list[ExtractedRequirement]:
        sql = (
            "SELECT * FROM requirements WHERE batch_id = ?"
        )
        params: list = [batch_id]
        if classification is not None:
            sql += " AND classification = ?"
            params.append(classification)
        if not include_excluded:
            sql += " AND user_excluded = 0"
        sql += " ORDER BY position ASC"
        return [self._row_to_requirement(r)
                for r in self._conn.execute(sql, params).fetchall()]

    def get_requirement(self, requirement_id: str) -> ExtractedRequirement | None:
        row = self._conn.execute(
            "SELECT * FROM requirements WHERE requirement_id = ?",
            (requirement_id,),
        ).fetchone()
        return self._row_to_requirement(row) if row else None

    # ─── User edits ──────────────────────────────────────────────

    def update_requirement_text(
        self, requirement_id: str, new_text: str,
    ) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE requirements SET text = ?, user_edited = 1 "
                "WHERE requirement_id = ?",
                (new_text, requirement_id),
            )
        self._touch_batch_for_requirement(requirement_id)

    def update_requirement_classification(
        self, requirement_id: str, new_kind: RequirementKind,
    ) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE requirements SET classification = ?, user_edited = 1 "
                "WHERE requirement_id = ?",
                (new_kind, requirement_id),
            )
        self._touch_batch_for_requirement(requirement_id)

    def set_excluded(self, requirement_id: str, excluded: bool) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE requirements SET user_excluded = ? "
                "WHERE requirement_id = ?",
                (1 if excluded else 0, requirement_id),
            )
        self._touch_batch_for_requirement(requirement_id)

    def mark_reviewed(self, batch_id: str) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE batches SET status = 'reviewed', updated_at = ? "
                "WHERE batch_id = ? AND status = 'extracted'",
                (_utc_iso(), batch_id),
            )

    def mark_exported(self, batch_id: str) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE batches SET status = 'exported', updated_at = ? "
                "WHERE batch_id = ?",
                (_utc_iso(), batch_id),
            )

    # ─── Verify results ──────────────────────────────────────────

    def save_verify_result(self, result: BatchVerifyResult) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO verify_results "
                "(requirement_id, batch_id, run_id, support_kind, "
                "confidence, inconclusive_reason, answer_text, markdown, "
                "citations_json, requires_dc_review, completed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    result.requirement_id, result.batch_id, result.run_id,
                    result.support_kind, result.confidence,
                    result.inconclusive_reason, result.answer_text,
                    result.markdown, json.dumps(result.citations),
                    1 if result.requires_dc_review else 0,
                    result.completed_at.isoformat(),
                ),
            )

    def get_verify_result(
        self, requirement_id: str,
    ) -> BatchVerifyResult | None:
        row = self._conn.execute(
            "SELECT * FROM verify_results WHERE requirement_id = ?",
            (requirement_id,),
        ).fetchone()
        return self._row_to_verify_result(row) if row else None

    def list_verify_results(self, batch_id: str) -> list[BatchVerifyResult]:
        rows = self._conn.execute(
            "SELECT vr.* FROM verify_results vr "
            "JOIN requirements r ON r.requirement_id = vr.requirement_id "
            "WHERE vr.batch_id = ? "
            "ORDER BY r.position ASC",
            (batch_id,),
        ).fetchall()
        return [self._row_to_verify_result(r) for r in rows]

    def mark_verified(self, batch_id: str) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE batches SET status = 'verified', updated_at = ? "
                "WHERE batch_id = ?",
                (_utc_iso(), batch_id),
            )

    # ─── Internals ───────────────────────────────────────────────

    def _touch_batch_for_requirement(self, requirement_id: str) -> None:
        row = self._conn.execute(
            "SELECT batch_id FROM requirements WHERE requirement_id = ?",
            (requirement_id,),
        ).fetchone()
        if row:
            self._conn.execute(
                "UPDATE batches SET updated_at = ? WHERE batch_id = ?",
                (_utc_iso(), row["batch_id"]),
            )

    def _row_to_requirement(self, row: sqlite3.Row) -> ExtractedRequirement:
        # v1 stores have no local_context_scope_json column even after
        # migration if the row was inserted under v1 — defaults handle
        # it, but be defensive with .get-like access.
        try:
            scope_json = row["local_context_scope_json"]
        except (IndexError, KeyError):
            scope_json = "[]"
        return ExtractedRequirement(
            requirement_id=row["requirement_id"],
            document_id=row["batch_id"],  # see note below
            text=row["text"],
            classification=row["classification"],
            classification_confidence=row["classification_confidence"],
            classification_reasons=json.loads(row["classification_reasons"]),
            source=SourceLocation.model_validate_json(row["source_json"]),
            parent_block_id=row["parent_block_id"],
            language=row["language"],
            is_compound_split=bool(row["is_compound_split"]),
            user_edited=bool(row["user_edited"]),
            user_excluded=bool(row["user_excluded"]),
            local_context_scope=json.loads(scope_json or "[]"),
        )

    def _row_to_verify_result(self, row: sqlite3.Row) -> BatchVerifyResult:
        return BatchVerifyResult(
            requirement_id=row["requirement_id"],
            batch_id=row["batch_id"],
            run_id=row["run_id"],
            support_kind=row["support_kind"],
            confidence=row["confidence"],
            inconclusive_reason=row["inconclusive_reason"],
            answer_text=row["answer_text"],
            markdown=row["markdown"],
            citations=json.loads(row["citations_json"]),
            requires_dc_review=bool(row["requires_dc_review"]),
            completed_at=datetime.fromisoformat(row["completed_at"]),
        )


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


__all__ = ["BatchStore", "BatchSummary", "BatchVerifyResult", "BatchStatus"]
