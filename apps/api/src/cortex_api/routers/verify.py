"""POST /verify — synchronous verify endpoint."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from cortex_ir.types import Locale, ProductId, SessionId

router = APIRouter(prefix="/verify", tags=["verify"])


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_text: str = Field(min_length=1, max_length=8000)
    language: Locale = "en"
    product_scope: list[ProductId] = Field(min_length=1)
    session_id: SessionId | None = None


@router.post("")
def verify(body: VerifyRequest, request: Request) -> dict:
    st = request.app.state.app_state
    engine = getattr(st, "verify_engine", None)
    if engine is None:
        raise HTTPException(
            status_code=503,
            detail="verify engine not initialised",
        )
    known = set(st.ontology.product_ids())
    unknown = [p for p in body.product_scope if p not in known]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown product(s): {unknown}")
    out = engine.verify(
        input_text=body.input_text,
        language=body.language,
        product_scope=body.product_scope,
        session_id=body.session_id,
    )
    return {
        "result": out.result.model_dump(mode="json"),
        "answer": out.answer_text,
        "markdown": out.markdown,
    }
