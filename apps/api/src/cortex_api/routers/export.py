"""Export skeleton."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from cortex_ir.export import ExportFormat

router = APIRouter(prefix="/export", tags=["export"])


@router.post("/sessions/{session_id}")
def export_session(
    session_id: str,
    request: Request,
    format: ExportFormat = Query(default="json"),
) -> dict:
    st = request.app.state.app_state
    sess = st.sessions.get(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="session not found")
    raise HTTPException(
        status_code=501,
        detail={
            "reason": "export requires analyses",
            "blocked_by_phase": "Phase 3 — verify mode walking skeleton",
            "session_id": session_id,
            "format": format,
            "analysis_count": sess.analysis_count,
        },
    )
