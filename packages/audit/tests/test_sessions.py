from pathlib import Path

from cortex_audit.sessions import SessionStore
from cortex_ir.session import SessionRecord
from cortex_ir.types import new_session_id, utcnow


def _record() -> SessionRecord:
    now = utcnow()
    return SessionRecord(
        session_id=new_session_id(),
        name="Acme RFP", locale="en", product_scope=["xsiam", "xdr"],
        alt_mode_enabled=False, state="active",
        created_at=now, updated_at=now, analysis_count=0,
    )


def test_create_get_roundtrip(state_db: Path, state_schema: Path):
    store = SessionStore.open(state_db, state_schema)
    r = _record()
    store.create(r)
    got = store.get(r.session_id)
    assert got is not None and got.session_id == r.session_id


def test_list_filters_by_state(state_db: Path, state_schema: Path):
    store = SessionStore.open(state_db, state_schema)
    a = _record(); store.create(a)
    b = _record(); store.create(b)
    store.update_state(b.session_id, "closed")
    assert {s.session_id for s in store.list(state="active")} == {a.session_id}
    assert {s.session_id for s in store.list(state="closed")} == {b.session_id}


def test_close_sets_closed_at(state_db: Path, state_schema: Path):
    store = SessionStore.open(state_db, state_schema)
    r = _record(); store.create(r)
    after = store.update_state(r.session_id, "closed")
    assert after is not None and after.state == "closed"
    assert after.closed_at is not None


def test_bump_analysis_count(state_db: Path, state_schema: Path):
    store = SessionStore.open(state_db, state_schema)
    r = _record(); store.create(r)
    store.bump_analysis_count(r.session_id)
    store.bump_analysis_count(r.session_id)
    got = store.get(r.session_id)
    assert got is not None and got.analysis_count == 2


def test_update_state_returns_none_for_unknown_session(state_db, state_schema):
    store = SessionStore.open(state_db, state_schema)
    assert store.update_state("0"*32, "closed") is None
