"""Analysis result IR — verdict-level, export-friendly."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from cortex_ir.types import (
    Locale, ProductId, RunId, Sha256Hex, SessionId, UtcDatetime,
)

SupportKind = Literal[
    "native", "integration", "bundle", "partial", "unsupported", "inconclusive",
]
AnalysisMode = Literal["verify", "batch", "generate", "alt"]


class CitationRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_url: HttpUrl
    publication_id: str
    topic_id: str
    chunk_id: Sha256Hex
    excerpt: str = Field(max_length=600)
    breadcrumb: list[str] = Field(default_factory=list)
    matched_span: tuple[int, int] | None = None


class RuleFiring(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    rule_id: str
    chunk_id: Sha256Hex
    matched_text: str = Field(max_length=400)
    score_adjustment: float


class PerProductVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: ProductId
    support_kind: SupportKind
    confidence: float = Field(ge=0.0, le=1.0)
    citations: list[CitationRef] = Field(default_factory=list)
    rule_trace: list[RuleFiring] = Field(default_factory=list)
    downgrade_reasons: list[str] = Field(default_factory=list)


class AnalysisResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: RunId
    session_id: SessionId | None = None
    mode: AnalysisMode
    input_text: str = Field(min_length=1)
    language: Locale
    product_scope: list[ProductId] = Field(min_length=1)
    per_product: list[PerProductVerdict] = Field(min_length=1)
    overall_support_kind: SupportKind
    overall_confidence: float = Field(ge=0.0, le=1.0)
    requires_dc_review: bool
    alt_recommendation_id: str | None = None
    notes: str | None = None
    created_at: UtcDatetime
    completed_at: UtcDatetime | None = None
