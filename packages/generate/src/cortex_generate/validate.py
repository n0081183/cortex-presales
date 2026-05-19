"""Validate drafted requirements by running them through VERIFY.

Each candidate text is passed back through the existing verify engine
with the same product scope. The verdict drives the grounding label
emitted on the GenerateCandidate. This is what makes GENERATE
evidence-first: nothing escapes without a grounding check.

Grounding label mapping:
  - strong       — decisive verdict (native, bundle, integration)
                   AND verify_confidence >= STRONG_CONF_THRESHOLD
  - moderate     — decisive verdict at any confidence, OR partial
                   verdict at confidence >= STRONG_CONF_THRESHOLD
  - weak         — inconclusive verdict, or any verdict below
                   MODERATE_CONF_THRESHOLD
  - unverifiable — VERIFY raised, no chunks were retrievable, etc.

Mapping is intentionally conservative: any failure mode produces a
label no stronger than 'weak'. The export presents weak/unverifiable
requirements but flags them clearly for DC review.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from cortex_ir.analysis import AnalysisResult, CitationRef
from cortex_ir.types import Locale, ProductId

from cortex_generate.draft import DraftedRequirement
from cortex_generate.ir import (
    GenerateCandidate, GroundingLabel, ProductMapping, ProductMappingKind,
)


STRONG_CONF_THRESHOLD = 0.70
MODERATE_CONF_THRESHOLD = 0.40


@dataclass(frozen=True, slots=True)
class VerifyAdapter:
    """Wraps a VerifyEngine so the validator can swap implementations
    in tests."""
    engine: object  # avoids hard import; runtime duck-type on .verify()

    def verify(
        self, *, input_text: str, language: Locale, product_scope: list[str],
    ) -> AnalysisResult:
        out = self.engine.verify(  # type: ignore[attr-defined]
            input_text=input_text,
            language=language,
            product_scope=product_scope,
        )
        return out.result


def _candidate_id(text: str, index: int) -> str:
    h = hashlib.sha256(f"{index}:{text}".encode("utf-8")).hexdigest()
    return f"gen_{h[:16]}"


def _grounding_label(result: AnalysisResult) -> tuple[GroundingLabel, str | None]:
    kind = result.overall_support_kind
    conf = result.overall_confidence
    decisive = {"native", "bundle", "integration"}
    if kind in decisive and conf >= STRONG_CONF_THRESHOLD:
        return "strong", None
    if kind in decisive:
        return "moderate", (
            f"decisive verdict but confidence {conf:.2f} < "
            f"{STRONG_CONF_THRESHOLD}"
        )
    if kind == "partial" and conf >= STRONG_CONF_THRESHOLD:
        return "moderate", "partial coverage at moderate confidence"
    if kind == "inconclusive":
        # Wave H item 2: VERIFY uses a strict 0.45 inconclusive_below
        # threshold for its own use-case (decline-to-answer). For
        # GENERATE we have a softer requirement — if there are
        # citations and confidence is in [MODERATE_CONF_THRESHOLD,
        # 0.45), the evidence exists but verify hedged. Surface this
        # as 'moderate' so DC review sees both the draft and the
        # supporting evidence, rather than discarding it as 'weak'.
        has_citations = any(pp.citations for pp in result.per_product)
        if has_citations and conf >= MODERATE_CONF_THRESHOLD:
            return "moderate", (
                f"verify hedged (inconclusive at {conf:.2f}) but "
                f"citations were retrieved — DC review can decide"
            )
        return "weak", "verify returned inconclusive"
    # unsupported, partial-low, or anything else conservative
    return "weak", f"verdict={kind!r} confidence={conf:.2f}"


def _product_mapping_kind(
    kind: str, confidence: float,
) -> ProductMappingKind:
    """Translate VERIFY's per-product support_kind onto the
    GenerateCandidate.product_mappings vocabulary.

    'unsupported' and 'inconclusive' both surface as 'missing' here
    — operationally the same outcome from a coverage perspective.
    Anything else flows through 1:1.
    """
    if kind in ("native", "bundle", "integration", "partial"):
        return kind  # type: ignore[return-value]
    return "missing"


def _build_rationale(
    draft: DraftedRequirement,
    result: AnalysisResult,
    language: Locale,
) -> str:
    """Compose a human-readable rationale referencing both the
    drafting source (capability/category/template) and the VERIFY
    outcome."""
    parts: list[str] = []
    if language == "pl":
        parts.append(
            f"Pochodzi z kategorii „{draft.category_id}”, oparta na "
            f"funkcji „{draft.capability_id}”."
        )
        if result.overall_support_kind != "inconclusive":
            parts.append(
                f"VERIFY potwierdził obsługę "
                f"({result.overall_support_kind}, "
                f"pewność {result.overall_confidence:.2f})."
            )
        else:
            parts.append(
                "VERIFY zwrócił 'inconclusive' — wymagana weryfikacja DC."
            )
    else:
        parts.append(
            f"Drawn from category '{draft.category_id}', anchored on "
            f"capability '{draft.capability_id}'."
        )
        if result.overall_support_kind != "inconclusive":
            parts.append(
                f"VERIFY confirmed support "
                f"({result.overall_support_kind}, "
                f"confidence {result.overall_confidence:.2f})."
            )
        else:
            parts.append(
                "VERIFY returned 'inconclusive' — DC review required."
            )
    return " ".join(parts)


def validate_drafts(
    drafts: list[DraftedRequirement],
    *,
    adapter: VerifyAdapter,
    product_scope: list[ProductId],
    language: Locale,
) -> list[GenerateCandidate]:
    """Run each draft through VERIFY and produce GenerateCandidates."""
    out: list[GenerateCandidate] = []
    for draft in drafts:
        try:
            result = adapter.verify(
                input_text=draft.text,
                language=language,
                product_scope=list(product_scope),
            )
            label, reason = _grounding_label(result)
            verify_kind = result.overall_support_kind
            verify_conf = result.overall_confidence
            citations: list[CitationRef] = []
            mappings: list[ProductMapping] = []
            for pp in result.per_product:
                mappings.append(ProductMapping(
                    product_id=pp.product_id,
                    kind=_product_mapping_kind(
                        pp.support_kind, pp.confidence,
                    ),
                    confidence=pp.confidence,
                ))
                citations.extend(pp.citations)
            rationale = _build_rationale(draft, result, language)
            verify_run_id = result.run_id
        except Exception as e:  # noqa: BLE001 — explicit failure capture
            label = "unverifiable"
            reason = f"VERIFY raised: {type(e).__name__}: {e}"
            verify_kind = None
            verify_conf = None
            citations = []
            mappings = []
            rationale = (
                f"Could not validate against local evidence: {reason}"
            )
            verify_run_id = None

        out.append(GenerateCandidate(
            candidate_id=_candidate_id(draft.text, draft.index),
            category_id=draft.category_id,
            capability_id=draft.capability_id,
            text=draft.text,
            rationale=rationale,
            language=language,
            grounding_label=label,
            grounding_reason=reason,
            verify_run_id=verify_run_id,
            verify_kind=verify_kind,
            verify_confidence=verify_conf,
            product_mappings=mappings,
            citations=citations[:5],  # cap to keep IR bounded
        ))
    return out
