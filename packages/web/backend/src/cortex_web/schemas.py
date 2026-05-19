"""Pydantic schemas for the web API.

These wrap the underlying cortex_pipeline / cortex_intake / cortex_generate
results into shapes optimized for the UI:
  * camelCase responses (the UI deserializes to TypeScript naturally)
  * flat result rows for tables
  * citation objects with stable IDs the UI can key/scroll to

All inputs validate `language ∈ {'en','pl'}` and `product_scope` against
the ontology before the verify engine sees them — the goal is to fail
fast at the HTTP layer with a clear 422 rather than deep inside the
pipeline.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


Language = Literal["en", "pl"]
SupportKind = Literal["native", "addon", "unsupported", "inconclusive"]


# ─── Common ─────────────────────────────────────────────────────────


class Citation(BaseModel):
    """A single evidence pointer the UI renders in the evidence panel."""
    model_config = ConfigDict(extra="forbid")
    citation_id: str
    chunk_id: str
    publication_id: str
    source_url: str
    breadcrumb: list[str] = Field(default_factory=list)
    snippet: str
    matched_text: str | None = None
    char_offset_start: int = 0
    char_offset_end: int = 0


class ProductInfo(BaseModel):
    """A Cortex product entry from the ontology, for the multi-select."""
    model_config = ConfigDict(extra="forbid")
    product_id: str
    display_name: str
    aliases: list[str] = Field(default_factory=list)


# ─── Verify ─────────────────────────────────────────────────────────


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_text: str = Field(min_length=1, max_length=4000)
    language: Language
    product_scope: list[str] = Field(min_length=1, max_length=10)


class PerProductResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: str
    support_kind: SupportKind
    confidence: float
    citation_count: int


class VerifyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    bundle_id: str
    input_text: str
    language: Language
    product_scope: list[str]
    overall_support_kind: SupportKind
    overall_confidence: float
    requires_dc_review: bool
    answer_text: str
    answer_markdown: str
    per_product: list[PerProductResult]
    citations: list[Citation]
    completed_at: str  # ISO


# ─── Generate ───────────────────────────────────────────────────────


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_text: str = Field(min_length=1, max_length=4000)
    language: Language
    product_scope: list[str] = Field(min_length=1, max_length=10)


class GenerateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_id: str
    input_text: str
    language: Language
    product_scope: list[str]
    draft_text: str
    draft_markdown: str
    requires_dc_review: bool
    completed_at: str


# ─── Recommend (alternative products) ───────────────────────────────


class RecommendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_text: str = Field(min_length=1, max_length=4000)
    language: Language
    top_k: int = Field(default=5, ge=1, le=10)


class RecommendCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: str
    display_name: str
    score: float
    hit_count: int
    top_snippet: str
    top_chunk_id: str | None


class RecommendResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_text: str
    language: Language
    candidates: list[RecommendCandidate]
    completed_at: str


# ─── Intake ─────────────────────────────────────────────────────────


class IntakeRequirement(BaseModel):
    """One extracted requirement, editable by the user before batch run."""
    model_config = ConfigDict(extra="forbid")
    requirement_id: str
    text: str
    section_path: list[str] = Field(default_factory=list)
    inferred_product_scope: list[str] = Field(default_factory=list)
    page_number: int | None = None
    is_excluded: bool = False
    """User can toggle this to skip a requirement from the batch run."""


class IntakeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intake_id: str
    document_id: str
    source_filename: str
    page_count: int | None
    requirement_count: int
    requirements: list[IntakeRequirement]
    warnings: list[str] = Field(default_factory=list)


# ─── Batch ──────────────────────────────────────────────────────────


class BatchStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intake_id: str
    language: Language
    default_product_scope: list[str] = Field(min_length=1, max_length=10)
    requirements: list[IntakeRequirement]
    """The full list as edited by the user. is_excluded=True rows are
    persisted but not verified."""


class BatchStartResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: str
    total: int
    excluded: int
    queued: int


class BatchResultRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_id: str
    requirement_text: str
    section_path: list[str]
    support_kind: SupportKind
    confidence: float
    inconclusive_reason: str | None
    requires_dc_review: bool
    answer_text: str
    answer_markdown: str
    citations: list[Citation]
    completed_at: str


class BatchProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: str
    state: Literal["queued", "running", "completed", "failed"]
    total: int
    completed: int
    failed: int
    started_at: str | None
    finished_at: str | None
    error_msg: str | None
    results: list[BatchResultRow]
    """Streamed results — present from the first verify onward; the
    UI can render the table progressively."""


# ─── Diagnostics ────────────────────────────────────────────────────


class DiagnosticsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    versions: dict
    """ir_version, chunker_version, rules_version, ontology_version,
    aliases_version."""
    active_bundle_memory: dict | None
    """Live memory_estimate() from the factory if attached; else a
    file-size estimate. See cortex_sync.status_api."""
    products_available: list[ProductInfo]
    calibration_health: dict
    """{decisive_count, indecisive_count, avg_confidence_decisive,
    last_calibrated_at} from the audit log over the last 24h."""


# ─── Admin ──────────────────────────────────────────────────────────


class WhoamiResponse(BaseModel):
    """Response for /api/whoami.

    Promoted from an ad-hoc dict to a typed schema so the generated
    TypeScript surface includes ``is_admin`` and the frontend can
    show/hide the admin link without runtime probing.
    """
    model_config = ConfigDict(extra="forbid")
    user_id: str
    auth_disabled: bool
    is_admin: bool


class UsageRow(BaseModel):
    """One row of /api/admin/usage — counts of web_request audit rows
    bucketed by (user_id, endpoint)."""
    model_config = ConfigDict(extra="forbid")
    user_id: str
    endpoint: str
    count: int


class UsageResponse(BaseModel):
    """Aggregated usage over a configurable lookback window.

    ``window_hours`` mirrors the requested filter so the UI can label
    the chart accurately. ``rows`` is sorted by descending count for
    visual consistency.
    """
    model_config = ConfigDict(extra="forbid")
    window_hours: int
    total: int
    """Total web_request rows across all (user, endpoint) pairs."""
    rows: list[UsageRow]


# ─── Latency histograms (Wave Q) ─────────────────────────────────


class LatencyRow(BaseModel):
    """One row of /api/admin/latency — per-endpoint latency stats."""
    model_config = ConfigDict(extra="forbid")
    endpoint: str
    count: int
    p50_ms: float
    p95_ms: float
    avg_ms: float


class LatencyResponse(BaseModel):
    """Aggregated per-endpoint latency over a configurable window."""
    model_config = ConfigDict(extra="forbid")
    window_hours: int
    rows: list[LatencyRow]
