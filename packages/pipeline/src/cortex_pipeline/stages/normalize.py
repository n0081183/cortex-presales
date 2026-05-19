"""Stage 3: domain normalization.

Resolves products and capabilities to canonical IDs; picks a canonical
predicate (supports / requires_integration / includes_bundle / unknown)
from modal/verb hints. Carries unresolved terms forward.
"""
from __future__ import annotations

from cortex_ir.aliases import AliasMap
from cortex_ir.ontology import ProductOntology
from cortex_pipeline.ir import (
    CanonicalPredicate, ExtractedConstraints, NormalizedClaim,
)

_PREDICATE_HINTS: dict[CanonicalPredicate, tuple[str, ...]] = {
    "requires_integration": ("integration", "integrate", "integracja",
                             "integracji", "integrację"),
    "includes_bundle":      ("bundle", "tier", "license", "subscription",
                             "pakiet", "wariant"),
    "supports":             ("support", "provide", "have", "offer", "enable",
                             "include", "obsługuje", "wspiera", "zapewnia",
                             "umożliwia", "oferuje"),
}


def normalize_claim(
    extracted: ExtractedConstraints,
    aliases: AliasMap,
    ontology: ProductOntology,
) -> NormalizedClaim:
    text_low = extracted.parsed.raw_text.lower()

    canonical_products = _dedupe([p.product_id for p in extracted.products])
    canonical_capabilities = _dedupe([c.canonical for c in extracted.capabilities])

    predicate: CanonicalPredicate = "unknown"
    for cand, hints in _PREDICATE_HINTS.items():
        if any(h in text_low for h in hints):
            predicate = cand
            break

    return NormalizedClaim(
        extracted=extracted,
        canonical_products=canonical_products,
        canonical_capabilities=canonical_capabilities,
        canonical_predicate=predicate,
        normalized_versions=list(extracted.versions),
        normalized_platforms=list(extracted.platforms),
        unresolved_terms=list(extracted.unresolved_terms),
        polarity=extracted.polarity,
    )


def _dedupe(items: list[str]) -> list[str]:
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out
