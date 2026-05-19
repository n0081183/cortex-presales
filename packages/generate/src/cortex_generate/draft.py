"""Deterministic, evidence-first requirement drafting.

This module is intentionally LLM-free. Requirement text is produced by
template substitution: pick a (category, capability) pair, then render
one of the category's templates with the capability label in the
requested locale.

Determinism: the (category, capability, template) cycle is driven by
a hash of (request fingerprint, requirement_index). Two identical
requests produce byte-identical drafts.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from cortex_ir.categories import CategoryCatalog, CategoryDefinition
from cortex_ir.types import Locale

from cortex_generate.capabilities import CapabilityResolution, EvidencedCapability


@dataclass(frozen=True, slots=True)
class DraftedRequirement:
    """An ungrounded draft. Becomes a GenerateCandidate after VERIFY."""
    index: int
    text: str
    category_id: str
    capability_id: str
    capability_label: str  # locale-resolved
    template_used: str
    products_holding_capability: tuple[str, ...]


def _capability_label(cap: EvidencedCapability, language: Locale) -> str:
    """Return the short, RFP-clean label form.

    Strips any parenthetical gloss — e.g. ontology label
    "XDR Prevent (NGAV + EDR)" becomes "XDR Prevent". Parentheticals
    are documentation hints, not part of the product term, and they
    produce awkward requirement text when interpolated into templates.
    """
    raw = cap.capability_label_pl if language == "pl" else cap.capability_label_en
    return raw.split("(")[0].strip()


def _render(template: str, capability_label: str) -> str:
    return template.format(capability=capability_label)


def _plan_seed(request_fingerprint: str) -> int:
    return int.from_bytes(
        hashlib.sha256(request_fingerprint.encode("utf-8")).digest()[:4],
        "big",
    )


def _capabilities_for_category(
    cat: CategoryDefinition, resolution: CapabilityResolution,
) -> list[EvidencedCapability]:
    """Evidenced capabilities that belong to a category."""
    ev_by_id = {e.capability_id: e for e in resolution.evidenced}
    return [
        ev_by_id[c] for c in cat.capabilities if c in ev_by_id
    ]


def draft_requirements(
    *,
    request_fingerprint: str,
    catalog: CategoryCatalog,
    proposed_categories: list[str],
    resolution: CapabilityResolution,
    n: int,
    language: Locale,
) -> list[DraftedRequirement]:
    """Produce n drafted requirements by cycling through categories
    and their evidenced capabilities.

    Cycling rules:
      - Round-robin over proposed categories
      - Within a category, round-robin over its evidenced capabilities
      - Within a (category, capability), round-robin over templates
      - The starting offsets in each cycle are derived from the
        request fingerprint, so different fingerprints land on
        different draft sets

    If a proposed category has no evidenced capabilities in this
    resolution, it is skipped (the orchestrator records this).
    """
    # Filter proposed categories down to those with at least one
    # evidenced capability.
    usable_cats: list[CategoryDefinition] = []
    for cid in proposed_categories:
        try:
            cat = catalog.get(cid)
        except KeyError:
            continue
        if _capabilities_for_category(cat, resolution):
            usable_cats.append(cat)

    if not usable_cats:
        return []

    seed = _plan_seed(request_fingerprint)
    drafts: list[DraftedRequirement] = []
    seen_texts: set[str] = set()

    # Generate up to (3 * n) attempts to find n unique drafts.
    attempts = 0
    max_attempts = 3 * n + 10
    i = 0
    while len(drafts) < n and attempts < max_attempts:
        attempts += 1
        cat = usable_cats[(seed + i) % len(usable_cats)]
        caps = _capabilities_for_category(cat, resolution)
        cap = caps[(seed + i) % len(caps)]
        templates = (
            cat.templates_pl if language == "pl" else cat.templates_en
        )
        tmpl = templates[(seed + i) % len(templates)]
        label = _capability_label(cap, language)
        text = _render(tmpl, label)
        if text not in seen_texts:
            seen_texts.add(text)
            drafts.append(DraftedRequirement(
                index=len(drafts),
                text=text,
                category_id=cat.id,
                capability_id=cap.capability_id,
                capability_label=label,
                template_used=tmpl,
                products_holding_capability=cap.products,
            ))
        i += 1
    return drafts
