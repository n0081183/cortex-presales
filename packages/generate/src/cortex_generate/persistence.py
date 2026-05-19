"""SQLite persistence for GENERATE results.

Mirrors the BATCH store pattern: open via context manager, one run
per row, denormalized requirements for query-friendly access.
"""
from __future__ import annotations

import sqlite3
from importlib.resources import files
from pathlib import Path
from types import TracebackType
from typing import Self

from cortex_generate.ir import GenerateResult


SCHEMA_VERSION = 1


def _read_schema() -> str:
    return (
        files("cortex_generate")
        .joinpath("schema/generate.sql").read_text(encoding="utf-8")
    )


class GenerateStore:
    """Open with `GenerateStore.open(path)`. Use as context manager.

    Persists GenerateResult objects (one per run) plus a denormalized
    requirements table for query-friendly access (group-by-grounding,
    filter-by-category, etc).
    """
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
        # Sanity check schema version
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='version'"
        ).fetchone()
        if row is None or int(row["value"]) != SCHEMA_VERSION:
            raise RuntimeError(
                f"generate schema version mismatch at {path}: "
                f"got {row['value'] if row else 'none'}, "
                f"expected {SCHEMA_VERSION}"
            )
        return cls(conn, path)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    # ─── Operations ────────────────────────────────────────────────

    def insert(self, result: GenerateResult) -> None:
        """Persist a result. Idempotent on run_id (replaces)."""
        result_json = result.model_dump_json()
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO generate_runs "
                "(run_id, language, n_requirements, requested_at, "
                "completed_at, requires_dc_review, has_comparison, "
                "result_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    result.run_id,
                    result.request.language,
                    result.request.n_requirements,
                    result.created_at.isoformat(),
                    result.completed_at.isoformat()
                    if result.completed_at else None,
                    1 if result.requires_dc_review else 0,
                    1 if result.comparison else 0,
                    result_json,
                ),
            )
            # Drop and re-insert requirement rows for this run
            self._conn.execute(
                "DELETE FROM generate_requirements WHERE run_id = ?",
                (result.run_id,),
            )
            self._conn.executemany(
                "INSERT INTO generate_requirements "
                "(candidate_id, run_id, category_id, capability_id, "
                "grounding_label, verify_kind, verify_confidence, text) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        c.candidate_id, result.run_id, c.category_id,
                        c.capability_id, c.grounding_label,
                        c.verify_kind, c.verify_confidence, c.text,
                    )
                    for c in result.requirements
                ],
            )

    def get(self, run_id: str) -> GenerateResult | None:
        row = self._conn.execute(
            "SELECT result_json FROM generate_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return GenerateResult.model_validate_json(row["result_json"])

    def list_runs(self) -> list[str]:
        rows = self._conn.execute(
            "SELECT run_id FROM generate_runs ORDER BY requested_at DESC"
        ).fetchall()
        return [r["run_id"] for r in rows]
