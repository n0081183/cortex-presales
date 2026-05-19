"""Classify a sentence as technical / non_technical / metadata.

Rule-based, no LLM. Three signals:

1. **Capability hits**: the sentence mentions a known capability term
   (UEBA, SOAR, EDR, etc. — anything in `corpus/aliases.yaml`) or a
   known product (XSIAM, XDR, etc.).  Strong signal of `technical`.

2. **Modal-verb shape**: contains "shall / must / will / supports /
   provides / includes / requires / enables" — typical of system
   requirements.  Strong signal of `technical` when combined with #1.

3. **Non-technical markers**: words/phrases that mark process,
   commercial, legal, or organisational language ("supplier",
   "vendor", "warranty", "training", "delivery", "invoice", "SLA
   credit").

4. **Metadata markers**: short table-of-contents-like fragments,
   page numbers, copyright lines, contact info patterns.

The classifier is conservative: when signals conflict, prefer
`non_technical` (excluded from verify by default) over false-positive
`technical` flagging. A user can promote/demote in the preview/edit
step.

Why no ML
=========

Two reasons: (1) we want every classification decision traceable to a
specific reason string for the audit log; (2) rule-based does fine on
the regulator-spec domain (RFP-style language) and avoids a training
corpus we don't have. If the rule-based approach saturates, the next
step is a small fine-tuned classifier with calibrated probabilities,
not a generic LLM.
"""
from __future__ import annotations

import functools
import re
from pathlib import Path

import yaml

from cortex_intake.ir import RequirementKind

# ─── Knowledge: capabilities + products (loaded from corpus YAMLs) ─


@functools.cache
def _known_capability_terms() -> set[str]:
    """Lowercase set of all alias terms across capability clusters."""
    path = _aliases_path()
    if not path.exists():
        return set()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: set[str] = set()
    for cluster in raw.get("clusters", []):
        if cluster.get("type") != "capability":
            continue
        for key in ("en", "pl", "vendor_marketing"):
            for term in cluster.get(key, []):
                out.add(term.lower())
        if cluster.get("canonical"):
            out.add(cluster["canonical"].lower().replace("_", " "))
    return out


@functools.cache
def _known_product_terms() -> set[str]:
    path = _ontology_path()
    if not path.exists():
        return set()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: set[str] = set()
    for p in raw.get("products", []):
        for key in ("id", "label_en", "label_pl"):
            v = p.get(key)
            if v:
                out.add(v.lower())
        for a in p.get("aliases", []):
            out.add(a.lower())
    return out


def _aliases_path() -> Path:
    # packages/intake/src/cortex_intake/classify.py
    # parents[4] = repo root
    return Path(__file__).resolve().parents[4] / "corpus" / "aliases.yaml"


def _ontology_path() -> Path:
    return Path(__file__).resolve().parents[4] / "corpus" / "ontology" / "cortex.yaml"


# ─── Heuristic markers ─────────────────────────────────────────────


_MODAL_RE = re.compile(
    r"\b(shall|must|will|should|may|can|supports?|provides?|includes?|"
    r"requires?|enables?|integrat\w+|deploys?|runs?)\b",
    re.IGNORECASE,
)

_NON_TECH_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(supplier|vendor|contractor|bidder|tenderer)\b", re.I),
    re.compile(r"\b(warranty|invoice|payment|royalt|escrow)\b", re.I),
    re.compile(r"\b(training|certification|onboarding|kickoff)\b", re.I),
    re.compile(r"\b(SLA|service level agreement|service credit)\b", re.I),
    re.compile(r"\b(delivery|shipment|logistics|customs)\b", re.I),
    re.compile(r"\b(NDA|confidentiality|GDPR|RODO|licen[cs]e fee)\b", re.I),
    re.compile(r"\b(work\s?hours?|business\s?hours?|monday|response time)\b", re.I),
    re.compile(r"\b(phone|telephone|hotline)\s+support\b", re.I),
)

_METADATA_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*page\s+\d+\s*(of\s+\d+)?\s*$", re.I),
    re.compile(r"^\s*©\s*\d{4}"),
    re.compile(r"^\s*copyright\s+\d{4}", re.I),
    re.compile(r"^\s*\d+(\.\d+)*\s*$"),  # bare numbers ("3.1")
    re.compile(r"^[\s\.]*\.{3,}.*\d+\s*$"),  # TOC: "Section .... 12"
    re.compile(r"^\s*table of contents\s*$", re.I),
    re.compile(r"^\s*signature\b", re.I),
)


# ─── Main entry point ─────────────────────────────────────────────


def classify_requirement(
    text: str,
) -> tuple[RequirementKind, float, list[str]]:
    """Classify a candidate requirement.

    Returns:
        (kind, confidence, reasons) — kind is one of technical /
        non_technical / metadata; confidence ∈ [0, 1]; reasons is a
        list of human-readable strings explaining the decision.
    """
    text_low = text.lower().strip()
    reasons: list[str] = []

    # 1. Metadata short-circuit — these are document chrome.
    for pat in _METADATA_MARKERS:
        if pat.search(text_low):
            return "metadata", 0.95, [f"matches metadata pattern {pat.pattern!r}"]

    # Very short fragments are usually metadata (TOC entries, headings).
    if len(text) < 12:
        return "metadata", 0.8, ["text shorter than minimum requirement length"]

    # 2. Capability / product hits.
    capability_hits = _phrase_hits(text_low, _known_capability_terms())
    product_hits = _phrase_hits(text_low, _known_product_terms())
    if capability_hits:
        reasons.append(f"capability terms: {sorted(capability_hits)}")
    if product_hits:
        reasons.append(f"product terms: {sorted(product_hits)}")

    # 3. Non-technical markers.
    non_tech_hits: list[str] = []
    for pat in _NON_TECH_MARKERS:
        m = pat.search(text_low)
        if m:
            non_tech_hits.append(m.group(0))
    if non_tech_hits:
        reasons.append(f"non-technical markers: {non_tech_hits}")

    # 4. Modal-verb shape.
    has_modal = bool(_MODAL_RE.search(text_low))
    if has_modal:
        reasons.append("has modal/capability verb")

    # ─── Decision ─────────────────────────────────────────────────

    # Strong technical: capability hit AND modal verb, with no
    # overwhelming non-tech signal.
    if capability_hits and has_modal and len(non_tech_hits) <= 1:
        return "technical", 0.90, reasons
    if (capability_hits or product_hits) and has_modal:
        return "technical", 0.75, reasons
    # Capability mention without modal: weaker technical (e.g. "UEBA
    # is included in the standard tier" — declarative, but technical).
    if capability_hits or product_hits:
        # Only outweighed if non-tech markers dominate.
        if len(non_tech_hits) >= 2:
            return "non_technical", 0.55, reasons + [
                "capability mentioned but non-technical markers dominate",
            ]
        return "technical", 0.55, reasons
    # No capability/product hit. Modal verbs alone are too generic
    # (commercial requirements use 'shall' just as readily).
    if non_tech_hits:
        return "non_technical", 0.80, reasons
    if has_modal:
        # Modal without domain anchor — most likely commercial.
        return "non_technical", 0.55, reasons + [
            "modal verb without capability/product anchor",
        ]
    # Nothing fired — most likely descriptive prose, not a requirement.
    return "non_technical", 0.30, reasons + [
        "no signals fired; defaulting to non_technical (low confidence)",
    ]


def _phrase_hits(text_low: str, vocab: set[str]) -> set[str]:
    """Word-boundary-aware hits of `vocab` phrases in `text_low`.

    For multi-word phrases ("user and entity behaviour analytics"),
    use substring match. For single tokens, require word boundaries.
    """
    out: set[str] = set()
    for term in vocab:
        if not term:
            continue
        if " " in term:
            if term in text_low:
                out.add(term)
        else:
            # Word-boundary single-token match. Escape regex specials.
            pat = re.compile(rf"\b{re.escape(term)}\b")
            if pat.search(text_low):
                out.add(term)
    return out


__all__ = ["classify_requirement"]
