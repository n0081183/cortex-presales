"""Append-only audit writer."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel

from cortex_audit._base import SqliteRepository
from cortex_ir.types import RunId, utcnow
from cortex_ir.version import IR_VERSION


class AuditWriter(SqliteRepository):
    @classmethod
    def open(cls, db_path: Path, schema_sql_path: Path) -> Self:
        return cls(db_path, schema_sql_path.read_text(encoding="utf-8"))

    def append(
        self, *,
        run_id: RunId,
        stage: str,
        ir: BaseModel | dict[str, Any],
        duration_ms: int | None = None,
    ) -> int:
        if isinstance(ir, BaseModel):
            ir_kind = type(ir).__name__
            ir_json = ir.model_dump_json()
        else:
            ir_kind = "dict"
            ir_json = json.dumps(ir, default=str, sort_keys=True)
        with self.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO audit_log (run_id, stage, ir_version, ir_kind, "
                "ir_json, duration_ms, created_at) VALUES (?,?,?,?,?,?,?)",
                (run_id, stage, IR_VERSION, ir_kind, ir_json,
                 duration_ms, utcnow().isoformat()),
            )
            return int(cur.lastrowid or 0)
