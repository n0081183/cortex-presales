"""Sessions CRUD."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from cortex_ir.session import SessionCreate, SessionRecord, SessionState
from cortex_ir.types import new_session_id, utcnow

router = APIRouter(prefix="/sessions", tags=["sessions"])


@router.post("", response_model=SessionRecord, status_code=201)
def create_session(body: SessionCreate, request: Request) -> SessionRecord:
    st = request.app.state.app_state
    known = set(st.ontology.product_ids())
    unknown = [p for p in body.product_scope if p not in known]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown product(s): {unknown}")
    now = utcnow()
    record = SessionRecord(
        session_id=new_session_id(),
        name=body.name,
        locale=body.locale,
        product_scope=body.product_scope,
        alt_mode_enabled=body.alt_mode_enabled,
        state="active",
        created_at=now,
        updated_at=now,
        analysis_count=0,
        notes=body.notes,
    )
    return st.sessions.create(record)


@router.get("", response_model=list[SessionRecord])
def list_sessions(
    request: Request,
    state: SessionState | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> list[SessionRecord]:
    return request.app.state.app_state.sessions.list(state=state, limit=limit)


@router.get("/{session_id}", response_model=SessionRecord)
def get_session(session_id: str, request: Request) -> SessionRecord:
    rec = request.app.state.app_state.sessions.get(session_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="session not found")
    return rec


@router.post("/{session_id}/close", response_model=SessionRecord)
def close_session(session_id: str, request: Request) -> SessionRecord:
    rec = request.app.state.app_state.sessions.update_state(session_id, "closed")
    if rec is None:
        raise HTTPException(status_code=404, detail="session not found")
    return rec
