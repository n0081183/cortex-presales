"""Stage 2: entity + constraint extraction.

Scans the requirement for product mentions (ontology labels and aliases),
capability mentions (via the alias map), version constraints, OS/platform
mentions, and unresolved domain-like phrases. Determines requirement
polarity (positive / negative / interrogative).
"""
from __future__ import annotations

import re
from typing import Any, Callable

from cortex_ir.aliases import AliasMap
from cortex_ir.ontology import ProductOntology
from cortex_pipeline.ir import (
    CapabilityMention, ExtractedConstraints, ParsedRequirement,
    PlatformMention, Polarity, ProductMention, VersionConstraint,
)
from cortex_pipeline.versioning import _OS_PATTERNS, parse_version_constraints

_INTERROGATIVE_STARTERS = {
    "en": {"does", "do", "is", "are", "can", "will", "would",
           "could", "should", "what", "which", "how"},
    "pl": {"czy", "jaki", "jaka", "jakie", "który", "ile"},
}


def extract_constraints(
    parsed: ParsedRequirement,
    ontology: ProductOntology,
    aliases: AliasMap,
) -> ExtractedConstraints:
    text = parsed.raw_text
    text_low = text.lower()

    products = _find_products(text, text_low, ontology)
    capabilities = _find_capabilities(text, text_low, aliases)
    # Wave H item 1: capability labels often contain product aliases as
    # substrings (e.g. capability "xdr_pro" label "XDR Pro" contains
    # product alias "XDR"). Without reconciliation, a requirement that
    # mentions only the capability ends up tagged with the contained
    # product, which then triggers a spurious scope_mismatch downstream.
    # Drop any product mention whose span lies entirely inside a
    # capability mention's span.
    products = _suppress_products_inside_capabilities(products, capabilities)
    versions = parse_version_constraints(text)
    platforms = _find_platforms(text, versions)

    matched_spans = (
        [(p.char_start, p.char_end) for p in products]
        + [(c.char_start, c.char_end) for c in capabilities]
    )
    unresolved = _find_unresolved(parsed, matched_spans, aliases, ontology)

    polarity = _determine_polarity(parsed)

    return ExtractedConstraints(
        parsed=parsed, products=products, capabilities=capabilities,
        versions=versions, platforms=platforms,
        unresolved_terms=unresolved, polarity=polarity,
    )


def _suppress_products_inside_capabilities(
    products: list[ProductMention],
    capabilities: list[CapabilityMention],
) -> list[ProductMention]:
    """Drop product mentions whose span is wholly inside a capability
    mention. Adjacent or merely overlapping spans are preserved —
    only complete containment counts.

    Example: text "XDR Pro" produces a CapabilityMention(0,7) for
    'xdr_pro' AND a ProductMention(0,3) for 'xdr' (matching 'XDR').
    The product mention is contained in the capability mention, so it
    is dropped. But for text "Cortex XDR provides XDR Pro analytics",
    the XDR at offset 7-10 is NOT inside any capability span and is
    kept; the second XDR at 20-23 IS inside the 'XDR Pro' capability
    span and is dropped. The end result is a single canonical 'xdr'
    product mention, which is the correct answer.
    """
    if not capabilities:
        return products
    cap_spans = [(c.char_start, c.char_end) for c in capabilities]
    kept: list[ProductMention] = []
    for p in products:
        if any(cs <= p.char_start and p.char_end <= ce
               for cs, ce in cap_spans):
            continue
        kept.append(p)
    return kept


def _find_products(text: str, text_low: str, ontology: ProductOntology) -> list[ProductMention]:
    out: list[ProductMention] = []
    for product in ontology.products:
        labels: list[tuple[str, float]] = [
            (product.id, 1.0),
            (product.label_en, 0.95),
            (product.label_pl, 0.95),
        ] + [(a, 0.9) for a in product.aliases]
        for label, conf in labels:
            if not label:
                continue
            for m in re.finditer(rf"\b{re.escape(label.lower())}\b", text_low):
                out.append(ProductMention(
                    product_id=product.id,
                    raw_text=text[m.start():m.end()],
                    char_start=m.start(), char_end=m.end(),
                    confidence=conf,
                ))
    return _dedupe_by(out, lambda p: (p.char_start, p.char_end))


def _find_capabilities(text: str, text_low: str, aliases: AliasMap) -> list[CapabilityMention]:
    out: list[CapabilityMention] = []
    for cluster in aliases.clusters:
        terms = [cluster.canonical, *cluster.en, *cluster.pl, *cluster.vendor_marketing]
        for term in terms:
            if not term or len(term) < 2:
                continue
            for m in re.finditer(rf"\b{re.escape(term.lower())}\b", text_low):
                out.append(CapabilityMention(
                    canonical=cluster.canonical,
                    raw_text=text[m.start():m.end()],
                    char_start=m.start(), char_end=m.end(),
                ))
    return _dedupe_by(out, lambda c: (c.char_start, c.char_end))


def _find_platforms(text: str, versions: list[VersionConstraint]) -> list[PlatformMention]:
    out: list[PlatformMention] = []
    for os_family, pat in _OS_PATTERNS.items():
        for m in pat.finditer(text):
            vc = next(
                (v for v in versions
                 if v.field == "os" and v.raw_text == m.group(0)),
                None,
            )
            out.append(PlatformMention(
                os_family=os_family,  # type: ignore[arg-type]
                version_constraint=vc,
                raw_text=m.group(0),
            ))
    return out


_UNRESOLVED_RE = re.compile(
    r"\b(?:[A-Z][a-z]{2,}\s+){0,3}[A-Z]{3,}\b|\b[A-Z][a-z]{4,}\b"
)

# Wave H item 2: generic subject nouns that templates commonly begin
# with, in EN and PL. _UNRESOLVED_RE flags any capitalized 5+ letter
# word that isn't a known product/alias, which catches things like
# "System" and "Platforma" at the start of PL template-generated text
# and short-circuits the calibrator to inconclusive via Gate 1. None
# of these are domain terms requiring DC review — they're just
# sentence subjects.
_GENERIC_SUBJECTS = {
    # EN
    "system", "platform", "solution", "product", "service", "tool",
    "vendor", "supplier", "customer", "client", "endpoint", "console",
    "agent", "module",
    # PL
    "system", "platforma", "rozwiązanie", "produkt", "usługa",
    "narzędzie", "dostawca", "klient", "agent", "moduł",
    "funkcjonalność", "funkcja",
}


def _find_unresolved(
    parsed: ParsedRequirement,
    matched_spans: list[tuple[int, int]],
    aliases: AliasMap,
    ontology: ProductOntology,
) -> list[str]:
    """Capitalized acronyms or proper nouns that didn't resolve to a known term."""
    text = parsed.raw_text
    known_product_terms = set()
    for p in ontology.products:
        known_product_terms.add(p.id.lower())
        known_product_terms.add(p.label_en.lower())
        known_product_terms.add(p.label_pl.lower())
        for a in p.aliases:
            known_product_terms.add(a.lower())
    out: list[str] = []
    seen: set[str] = set()
    for m in _UNRESOLVED_RE.finditer(text):
        s, e = m.span()
        if any(s < be and e > bs for bs, be in matched_spans):
            continue
        cand = m.group(0).strip()
        if cand.lower() in known_product_terms:
            continue
        if cand.lower() in _GENERIC_SUBJECTS:
            continue
        if aliases.resolve(cand) is not None:
            continue
        if cand in seen:
            continue
        seen.add(cand)
        out.append(cand)
    return out


def _determine_polarity(parsed: ParsedRequirement) -> Polarity:
    text_low = parsed.raw_text.lower().rstrip()
    starters = _INTERROGATIVE_STARTERS.get(parsed.language, set())
    if parsed.tokens and parsed.tokens[0].normalized in starters:
        return "interrogative"
    if text_low.endswith("?"):
        return "interrogative"
    if parsed.has_negation:
        return "negative"
    return "positive"


def _dedupe_by(items: list[Any], key: Callable[[Any], Any]) -> list[Any]:
    seen: set = set()
    out: list = []
    for it in items:
        k = key(it)
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out
