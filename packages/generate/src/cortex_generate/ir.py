"""Generate mode IR.

Mirrors the verify-side IR (AnalysisResult, PerProductVerdict, ...) so
generated requirements can round-trip through VERIFY for grounding.

Pipeline summary:
    GenerateRequest
      → proposed_categories
        → candidate texts (templated, deterministic)
          → VERIFY each candidate against the manifest
            → grounding label (strong / moderate / weak / unverifiable)
              → GenerateResult (requirements + optional comparison)
"""
from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cortex_ir.analysis import CitationRef
from cortex_ir.types import (
    CapabilityId, Locale, ProductId, RunId, SessionId, UtcDatetime,
)

# ─── Inputs ────────────────────────────────────────────────────────


ProductSelectionMode = Literal["explicit", "auto"]

GroundingLabel = Literal["strong", "moderate", "weak", "unverifiable"]

ProductMappingKind = Literal[
    "native", "bundle", "integration", "partial", "missing",
]


class GenerateRequest(BaseModel):
    """Top-level request for the GENERATE flow.

    All fields default to safe values; the minimum required input is
    a functional description.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)

    functional_description: str = Field(
        min_length=10, max_length=2000,
        description=(
            "Natural-language description of what the customer is "
            "trying to solve. Used for auto-product-selection and "
            "narrative framing in the export."
        ),
    )
    product_selection_mode: ProductSelectionMode = "explicit"
    products: list[ProductId] = Field(
        default_factory=list,
        description=(
            "Products to ground against. Required when "
            "product_selection_mode == 'explicit'. When 'auto', "
            "leave empty; the orchestrator will fill this in."
        ),
    )
    categories: list[str] = Field(
        default_factory=list,
        description=(
            "Category IDs (from the categories catalog) to draw "
            "requirements from. Empty list → all available categories."
        ),
    )
    custom_categories: list[str] = Field(
        default_factory=list, max_length=10,
        description=(
            "Free-text category labels supplied by the user. The "
            "generator emits one requirement per custom category, "
            "marked weak unless an ontology capability matches by "
            "keyword."
        ),
    )
    n_requirements: int = Field(default=10, ge=1, le=100)
    language: Locale = "en"
    style_instructions: str | None = Field(default=None, max_length=500)
    enable_internet_enrichment: bool = False

    # Alternative mode: when populated, the generator runs the same
    # requirement set against each option and produces a comparison.
    alternative_options: list["AlternativeOption"] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_modes(self) -> Self:
        if self.product_selection_mode == "explicit" and not self.products:
            raise ValueError(
                "products must be non-empty when "
                "product_selection_mode == 'explicit'"
            )
        if self.alternative_options and len(self.alternative_options) < 2:
            raise ValueError(
                "alternative_options requires at least 2 options"
            )
        return self


class AlternativeOption(BaseModel):
    """One option in alternative mode — a single product or a bundle."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(min_length=1, max_length=80)
    products: list[ProductId] = Field(min_length=1)


GenerateRequest.model_rebuild()


# ─── Candidate / result ────────────────────────────────────────────


class ProductMapping(BaseModel):
    """How a single product handles one requirement."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    product_id: ProductId
    kind: ProductMappingKind
    confidence: float = Field(ge=0.0, le=1.0)


class GenerateCandidate(BaseModel):
    """A drafted requirement after grounding through VERIFY."""
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(pattern=r"^gen_[0-9a-f]{16}$")
    category_id: str
    capability_id: CapabilityId
    text: str = Field(min_length=10, max_length=600)
    rationale: str = Field(min_length=10, max_length=1000)
    language: Locale

    grounding_label: GroundingLabel
    grounding_reason: str | None = Field(default=None, max_length=300)
    verify_run_id: RunId | None = None
    verify_kind: str | None = None
    verify_confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    product_mappings: list[ProductMapping] = Field(default_factory=list)
    citations: list[CitationRef] = Field(default_factory=list)


class OptionScore(BaseModel):
    """Per-option roll-up in alternative mode."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    option_id: str
    option_label: str
    coverage_score: float = Field(
        ge=0.0, le=1.0,
        description=(
            "Fraction of requirements where the option is "
            "native/bundle/integration (not missing or partial)."
        ),
    )
    gap_score: float = Field(
        ge=0.0, le=1.0,
        description=(
            "Fraction of requirements where the option is "
            "missing or partial. coverage + gap = 1.0."
        ),
    )
    confidence_score: float = Field(
        ge=0.0, le=1.0,
        description=(
            "Mean VERIFY confidence across all requirements when "
            "evaluated against this option's product set."
        ),
    )
    notes: str = ""


class ProductComparison(BaseModel):
    """Side-by-side scoring of two or more alternative options."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    options: list[OptionScore] = Field(min_length=2)
    recommendation_id: str | None = None
    recommendation_rationale: str = ""


class GenerateResult(BaseModel):
    """Full generation output."""
    model_config = ConfigDict(extra="forbid")

    run_id: RunId
    session_id: SessionId | None = None
    request: GenerateRequest
    proposed_categories: list[str]
    resolved_products: list[ProductId]
    requirements: list[GenerateCandidate]

    comparison: ProductComparison | None = None

    requires_dc_review: bool = True
    review_notice: str = (
        "This output was generated automatically and MUST be reviewed "
        "by a Cortex Domain Consultant before delivery to a customer."
    )

    created_at: UtcDatetime
    completed_at: UtcDatetime | None = None
