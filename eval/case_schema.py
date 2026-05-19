"""Pydantic schemas for eval/gold/verify/*.yaml gold cases.

A gold case is a self-contained eval input: requirement, product
scope, an inline corpus of chunks the engine should retrieve over,
and the expected verdict. Every field is strict (`extra="forbid"`)
so typos in YAML fail at load time, not during a run.

A gold case PASSES iff every `expected` assertion passes:
  - support_kind matches
  - inconclusive_reason matches (when expected is inconclusive)
  - confidence ∈ [confidence_min, confidence_max]
  - returned citations all come from allowed_citation_publications
    (if non-empty)
  - returned citations include at least one from
    required_citation_publications (if non-empty)
  - citation count ≥ min_citation_count
  - requires_dc_review matches if specified
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from cortex_ir.analysis import SupportKind
from cortex_pipeline.ir import InconclusiveReason


# ─── Corpus chunk spec ─────────────────────────────────────────────


class CorpusChunkSpec(BaseModel):
    """An inline chunk spec. Materialises to a real Chunk at runtime via
    Chunk.compute_id()."""
    model_config = ConfigDict(extra="forbid")

    publication_id: str = Field(min_length=1, max_length=128)
    topic_id: str = Field(min_length=1, max_length=128)
    product_id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    text: str = Field(min_length=1)
    breadcrumb: list[str] = Field(default_factory=list)
    age_days: int = Field(
        default=30, ge=0, le=3650,
        description="Days between chunk.created_at and the eval run. "
                    "Controls the recency component of confidence.",
    )


# ─── Expected verdict ──────────────────────────────────────────────


class ExpectedVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    support_kind: SupportKind
    inconclusive_reason: InconclusiveReason | None = None
    confidence_min: float = Field(default=0.0, ge=0.0, le=1.0)
    confidence_max: float = Field(default=1.0, ge=0.0, le=1.0)
    allowed_citation_publications: list[str] = Field(default_factory=list)
    required_citation_publications: list[str] = Field(default_factory=list)
    min_citation_count: int = Field(default=0, ge=0)
    require_dc_review: bool | None = None

    @model_validator(mode="after")
    def _check_band(self) -> "ExpectedVerdict":
        if self.confidence_max < self.confidence_min:
            raise ValueError(
                f"confidence_max ({self.confidence_max}) < "
                f"confidence_min ({self.confidence_min})"
            )
        if self.support_kind == "inconclusive" and self.inconclusive_reason is None:
            raise ValueError(
                "inconclusive_reason is required when support_kind=inconclusive"
            )
        if self.support_kind != "inconclusive" and self.inconclusive_reason is not None:
            raise ValueError(
                "inconclusive_reason must be null when support_kind is not inconclusive"
            )
        return self


# ─── Gold case ─────────────────────────────────────────────────────


class GoldCase(BaseModel):
    """One self-contained eval case."""
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(pattern=r"^[a-z0-9_]+$", min_length=3, max_length=80)
    language: Literal["en", "pl"]
    requirement: str = Field(min_length=1, max_length=4000)
    product_scope: list[str] = Field(min_length=1)
    corpus: list[CorpusChunkSpec] = Field(default_factory=list)
    expected: ExpectedVerdict
    notes: str = ""

    @model_validator(mode="after")
    def _check_product_scope(self) -> "GoldCase":
        # Every chunk product_id should be in scope OR irrelevant
        # (other products' chunks are OK — they exercise filtering).
        for p in self.product_scope:
            if not p or not p.replace("_", "").isalnum():
                raise ValueError(f"invalid product_id in scope: {p!r}")
        return self


# ─── Loader ────────────────────────────────────────────────────────


def load_case(path: Path) -> GoldCase:
    """Load and validate a single gold case YAML."""
    if not path.exists():
        raise FileNotFoundError(f"gold case not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"gold case is not a mapping: {path}")
    return GoldCase.model_validate(raw)


def load_cases(directory: Path) -> list[GoldCase]:
    """Load every *.yaml gold case in `directory`, sorted by case_id.

    Raises if the directory doesn't exist or if any file fails
    validation. Duplicate case_ids raise.
    """
    if not directory.exists():
        raise FileNotFoundError(f"gold directory not found: {directory}")
    cases: list[GoldCase] = []
    seen: set[str] = set()
    for path in sorted(directory.glob("*.yaml")):
        case = load_case(path)
        if case.case_id in seen:
            raise ValueError(f"duplicate case_id: {case.case_id}")
        seen.add(case.case_id)
        cases.append(case)
    return cases
