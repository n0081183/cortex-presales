"""Session record + create payload."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cortex_ir.types import Locale, ProductId, SessionId, UtcDatetime

SessionState = Literal["active", "closed", "exported", "archived"]


class SessionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: SessionId
    name: str = Field(min_length=1, max_length=200)
    locale: Locale
    product_scope: list[ProductId] = Field(min_length=1)
    alt_mode_enabled: bool = False
    state: SessionState
    created_at: UtcDatetime
    updated_at: UtcDatetime
    closed_at: UtcDatetime | None = None
    analysis_count: int = Field(default=0, ge=0)
    notes: str | None = Field(default=None, max_length=2000)


class SessionCreate(BaseModel):
    """Request body for POST /sessions."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    locale: Locale = "en"
    product_scope: list[ProductId] = Field(min_length=1)
    alt_mode_enabled: bool = False
    notes: str | None = Field(default=None, max_length=2000)
