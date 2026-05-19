"""Sync run + log entry IR."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cortex_ir.types import ProductId, PublicationId, SyncRunId, UtcDatetime

SyncRunState   = Literal["pending", "running", "success", "partial", "failed"]
SyncEntryState = Literal["fetched", "skipped", "failed"]


class SyncLogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sync_run_id: SyncRunId
    publication_id: PublicationId
    state: SyncEntryState
    bytes: int | None = Field(default=None, ge=0)
    duration_ms: int | None = Field(default=None, ge=0)
    error_message: str | None = None
    logged_at: UtcDatetime


class SyncRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sync_run_id: SyncRunId
    state: SyncRunState
    products: list[ProductId] = Field(min_length=1)
    started_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    documents_fetched: int = Field(default=0, ge=0)
    documents_skipped: int = Field(default=0, ge=0)
    documents_failed: int = Field(default=0, ge=0)
    error_message: str | None = None
