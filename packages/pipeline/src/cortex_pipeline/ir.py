"""Pipeline-stage IRs.

One module per stage's input/output contract. Every IR is persisted to
audit.sqlite immediately after the stage emits it, so verify runs are
fully replayable from the audit log.
"""
from __future__ import annotations

import hashlib
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cortex_ir.analysis import CitationRef, RuleFiring, SupportKind
from cortex_ir.chunk import Chunk
from cortex_ir.types import ChunkId, Locale, ProductId, RunId

# ─── Stage 1: parse ────────────────────────────────────────────────

class TokenInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str
    normalized: str
    position: int
    char_start: int
    char_end: int
    is_alpha: bool
    is_digit: bool
    is_punct: bool


class ParsedRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: RunId
    raw_text: str
    language: Locale
    sentences: list[str]
    tokens: list[TokenInfo]
    has_negation: bool
    modal_verbs: list[str]


# ─── Versions (shared by stages 2, 3, 7, 8) ────────────────────────

VersionOp = Literal["eq", "ge", "le", "gt", "lt", "range"]
VersionField = Literal["agent", "product", "content", "os", "unknown"]


class VersionConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    field: VersionField
    op: VersionOp
    value: str | None = None
    min_value: str | None = None
    max_value: str | None = None
    inclusive_min: bool = True
    inclusive_max: bool = True
    raw_text: str


# ─── Stage 2: extract ──────────────────────────────────────────────

class ProductMention(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: ProductId
    raw_text: str
    char_start: int
    char_end: int
    confidence: float = Field(ge=0.0, le=1.0)


class CapabilityMention(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    canonical: str
    raw_text: str
    char_start: int
    char_end: int


class PlatformMention(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    os_family: Literal["windows", "macos", "linux", "ios", "android", "unknown"]
    version_constraint: VersionConstraint | None = None
    raw_text: str


Polarity = Literal["positive", "negative", "interrogative"]


class ExtractedConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parsed: ParsedRequirement
    products: list[ProductMention]
    capabilities: list[CapabilityMention]
    versions: list[VersionConstraint]
    platforms: list[PlatformMention]
    unresolved_terms: list[str]
    polarity: Polarity


# ─── Stage 3: normalize ────────────────────────────────────────────

CanonicalPredicate = Literal["supports", "requires_integration",
                             "includes_bundle", "unknown"]


class NormalizedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    extracted: ExtractedConstraints
    canonical_products: list[ProductId]
    canonical_capabilities: list[str]
    canonical_predicate: CanonicalPredicate
    normalized_versions: list[VersionConstraint]
    normalized_platforms: list[PlatformMention]
    unresolved_terms: list[str]
    polarity: Polarity


# ─── Stage 4: query ────────────────────────────────────────────────

class RetrievalQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str
    keywords: list[str]
    product_filter: list[ProductId]
    language: Locale
    top_k_dense: int
    top_k_lexical: int


# ─── Stage 5: retrieve ─────────────────────────────────────────────

HitSource = Literal["dense", "lexical", "fused"]


class RetrievalHit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    chunk_id: ChunkId
    score: float
    rank: int
    source: HitSource


class RetrievalHits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: RetrievalQuery
    hits: list[RetrievalHit]
    chunks: dict[str, Chunk] = Field(default_factory=dict)


# ─── Stage 6: rerank ───────────────────────────────────────────────

class RankedChunk(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    chunk_id: ChunkId
    rerank_score: float = Field(ge=0.0, le=1.0)
    fused_retrieval_score: float
    rank: int


class RankedEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: RetrievalQuery
    ranked: list[RankedChunk]
    chunks: dict[str, Chunk] = Field(default_factory=dict)


# ─── Stage 7: evidence claims ──────────────────────────────────────

ClaimPolarity = Literal["positive", "negative"]


def make_claim_id(chunk_id: str, rule_id: str, matched_text: str) -> str:
    """Content-addressed claim id (16-hex prefix of sha256)."""
    key = f"{chunk_id}|{rule_id}|{matched_text}".encode("utf-8")
    return hashlib.sha256(key).hexdigest()[:16]


class EvidenceClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    claim_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    chunk_id: ChunkId
    rule_id: str
    matched_text: str
    matched_char_start: int
    matched_char_end: int
    sentence_index: int = 0
    polarity: ClaimPolarity
    support_hint: SupportKind | None = None
    product_mentioned: ProductId | None = None
    canonical_capability: str | None = None
    version_mentions: list[VersionConstraint] = Field(default_factory=list)
    platform_mentions: list[PlatformMention] = Field(default_factory=list)
    rerank_score: float


# ─── Stage 8: rule validation ──────────────────────────────────────

class RuleApplication(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    rule_id: str
    claim_id: str
    chunk_id: ChunkId
    fired: bool
    score_adjustment: float
    reason: str


# ─── Stage 9: contradictions ───────────────────────────────────────

class Contradiction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: ProductId
    claim_a_id: str
    claim_b_id: str
    a_says: SupportKind
    b_says: SupportKind
    description: str


InconclusiveReason = Literal[
    "no_evidence", "low_confidence", "contradictions",
    "unresolved_terms", "ambiguous_scope", "scope_mismatch",
    "capability_mismatch",  # Wave E item 5
]


# ─── Stage 10: verdict reasoning ───────────────────────────────────

class VerdictReasoning(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: ProductId
    support_kind: SupportKind
    confidence: float = Field(ge=0.0, le=1.0)
    inconclusive_reason: InconclusiveReason | None = None
    requires_dc_review: bool
    citations: list[CitationRef]
    rule_trace: list[RuleFiring]
    downgrade_reasons: list[str]
    unresolved_terms: list[str]
    confidence_components: dict[str, float]
    contradictions: list[Contradiction] = Field(default_factory=list)


class CalibrationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    per_product: list[VerdictReasoning]
    overall_support_kind: SupportKind
    overall_confidence: float
    requires_dc_review: bool
