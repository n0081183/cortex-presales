"""Read-only audit accessor for replay and inspection."""
from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from cortex_audit._base import SqliteRepository


@dataclass(frozen=True)
class AuditRow:
    id: int
    run_id: str
    stage: str
    ir_version: int
    ir_kind: str
    ir_json: str
    duration_ms: int | None
    created_at: str

    def ir(self) -> dict:
        return json.loads(self.ir_json)


class AuditReader(SqliteRepository):
    @classmethod
    def open(cls, db_path: Path, schema_sql_path: Path) -> Self:
        return cls(db_path, schema_sql_path.read_text(encoding="utf-8"))

    def get_run(self, run_id: str) -> list[AuditRow]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, run_id, stage, ir_version, ir_kind, ir_json, "
                "duration_ms, created_at FROM audit_log WHERE run_id = ? "
                "ORDER BY id ASC",
                (run_id,),
            ).fetchall()
        return [AuditRow(**dict(r)) for r in rows]

    def iter_run_ids(self, since_iso: str | None = None) -> Iterator[str]:
        sql = "SELECT DISTINCT run_id FROM audit_log"
        params: tuple = ()
        if since_iso:
            sql += " WHERE created_at >= ?"
            params = (since_iso,)
        sql += " ORDER BY run_id"
        with self.connect() as conn:
            for r in conn.execute(sql, params):
                yield r["run_id"]
