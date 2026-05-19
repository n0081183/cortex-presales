import sqlite3
from pathlib import Path

import pytest

from cortex_audit.reader import AuditReader
from cortex_audit.writer import AuditWriter
from cortex_ir.session import SessionRecord
from cortex_ir.types import new_run_id, new_session_id, utcnow


def _ir() -> SessionRecord:
    now = utcnow()
    return SessionRecord(
        session_id=new_session_id(), name="x", locale="en",
        product_scope=["xsiam"], state="active",
        created_at=now, updated_at=now,
    )


def test_append_and_read(audit_db: Path, audit_schema: Path):
    w = AuditWriter.open(audit_db, audit_schema)
    r = AuditReader.open(audit_db, audit_schema)
    rid = new_run_id()
    w.append(run_id=rid, stage="parse", ir=_ir())
    w.append(run_id=rid, stage="normalize", ir=_ir(), duration_ms=12)
    rows = r.get_run(rid)
    assert [x.stage for x in rows] == ["parse", "normalize"]
    assert rows[1].duration_ms == 12


def test_append_only_blocks_updates_and_deletes(audit_db, audit_schema):
    w = AuditWriter.open(audit_db, audit_schema)
    w.append(run_id=new_run_id(), stage="parse", ir={"x": 1})
    with sqlite3.connect(audit_db) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE audit_log SET stage = 'mutated'")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM audit_log")
