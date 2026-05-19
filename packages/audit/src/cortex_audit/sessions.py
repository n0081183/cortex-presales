"""SessionStore on state.sqlite."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Self

from cortex_audit._base import SqliteRepository
from cortex_ir.session import SessionRecord, SessionState
from cortex_ir.types import SessionId, utcnow


def _parse(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


class SessionStore(SqliteRepository):
    @classmethod
    def open(cls, db_path: Path, schema_sql_path: Path) -> Self:
        return cls(db_path, schema_sql_path.read_text(encoding="utf-8"))

    def create(self, record: SessionRecord) -> SessionRecord:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO sessions (session_id, name, locale, "
                "product_scope_json, alt_mode_enabled, state, created_at, "
                "updated_at, closed_at, analysis_count, notes) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    record.session_id, record.name, record.locale,
                    json.dumps(record.product_scope),
                    int(record.alt_mode_enabled),
                    record.state,
                    record.created_at.isoformat(),
                    record.updated_at.isoformat(),
                    record.closed_at.isoformat() if record.closed_at else None,
                    record.analysis_count, record.notes,
                ),
            )
        return record

    def get(self, session_id: SessionId) -> SessionRecord | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,),
            ).fetchone()
        return self._to_record(row) if row else None

    def list(
        self, state: SessionState | None = None, limit: int = 100,
    ) -> list[SessionRecord]:
        sql = "SELECT * FROM sessions"
        params: tuple = ()
        if state:
            sql += " WHERE state = ?"
            params = (state,)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params = (*params, limit)
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._to_record(r) for r in rows]

    def update_state(
        self, session_id: SessionId, state: SessionState,
    ) -> SessionRecord | None:
        now_iso = utcnow().isoformat()
        with self.transaction() as conn:
            cur = conn.execute(
                "UPDATE sessions SET state = ?, updated_at = ?, "
                "closed_at = CASE WHEN ? IN ('closed','exported','archived') "
                "THEN COALESCE(closed_at, ?) ELSE closed_at END "
                "WHERE session_id = ?",
                (state, now_iso, state, now_iso, session_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get(session_id)

    def bump_analysis_count(self, session_id: SessionId) -> None:
        now_iso = utcnow().isoformat()
        with self.transaction() as conn:
            conn.execute(
                "UPDATE sessions SET analysis_count = analysis_count + 1, "
                "updated_at = ? WHERE session_id = ?",
                (now_iso, session_id),
            )

    @staticmethod
    def _to_record(row) -> SessionRecord:
        return SessionRecord(
            session_id=row["session_id"],
            name=row["name"],
            locale=row["locale"],
            product_scope=json.loads(row["product_scope_json"]),
            alt_mode_enabled=bool(row["alt_mode_enabled"]),
            state=row["state"],
            created_at=_parse(row["created_at"]),
            updated_at=_parse(row["updated_at"]),
            closed_at=_parse(row["closed_at"]),
            analysis_count=row["analysis_count"],
            notes=row["notes"],
        )
