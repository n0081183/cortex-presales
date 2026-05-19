"""Wave H tests: capability-label / product-alias collision +
templated-text retrieval recall.

These are unit tests on the verify-side fixes. The end-to-end gold-set
case `en_hard_capability_label_no_scope_mismatch` already exercises
the integration; these check the seams that case can't reach.
"""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from cortex_corpus.aliases import load_aliases
from cortex_corpus.ontology import load_ontology
from cortex_pipeline.stages.extract import extract_constraints
from cortex_pipeline.stages.normalize import normalize_claim
from cortex_pipeline.stages.parse import parse_requirement
from cortex_pipeline.stages.query import build_query

REPO = Path(__file__).resolve().parents[3]
ONTOLOGY_PATH = REPO / "corpus/ontology/cortex.yaml"
ALIASES_PATH = REPO / "corpus/aliases.yaml"


@pytest.fixture(scope="module")
def ontology():
    return load_ontology(ONTOLOGY_PATH)


@pytest.fixture(scope="module")
def aliases():
    return load_aliases(ALIASES_PATH)


def _parse(text: str, language: str = "en"):
    return parse_requirement(uuid4().hex, text, language)


# ─── Item 1: capability-label / product-alias suppression ──────────


def test_capability_label_suppresses_inner_product_alias(
    ontology, aliases,
):
    """'XDR Pro' is a capability label that contains the product
    alias 'XDR'. The product mention must be dropped."""
    parsed = _parse("Cortex XSIAM provides XDR Pro analytics natively.")
    extracted = extract_constraints(parsed, ontology, aliases)
    product_ids = {p.product_id for p in extracted.products}
    capability_ids = {c.canonical for c in extracted.capabilities}
    assert "xsiam" in product_ids
    assert "xdr_pro" in capability_ids
    # xdr must NOT be tagged just because 'XDR' is inside 'XDR Pro'
    assert "xdr" not in product_ids


def test_capability_label_keeps_genuine_outside_product_mention(
    ontology, aliases,
):
    """When the text genuinely mentions XDR as a separate product
    AND also mentions XDR Pro as a capability, both should be kept
    (the outside XDR is not contained in any capability span)."""
    parsed = _parse(
        "Cortex XDR provides XDR Pro analytics natively."
    )
    extracted = extract_constraints(parsed, ontology, aliases)
    product_ids = {p.product_id for p in extracted.products}
    capability_ids = {c.canonical for c in extracted.capabilities}
    assert "xdr" in product_ids
    assert "xdr_pro" in capability_ids


def test_scope_mismatch_does_not_fire_on_capability_label(
    ontology, aliases,
):
    """End-to-end of the normalize chain: when product_scope is
    ['xsiam'] and text mentions only 'XDR Pro' (no free XDR), the
    canonical_products list must NOT contain 'xdr'."""
    parsed = _parse("The system shall provide XDR Pro natively.")
    extracted = extract_constraints(parsed, ontology, aliases)
    normalized = normalize_claim(extracted, aliases, ontology)
    # No product mentioned in this requirement at all — the only
    # thing here is the capability.
    assert normalized.canonical_products == []
    assert "xdr_pro" in normalized.canonical_capabilities


# ─── Item 2: keyword surfacing + generic-subject stopwords ─────────


def test_keywords_include_tokenised_capability_label(
    ontology, aliases,
):
    """The raw label form AND its tokenisation must appear in the
    BM25 keyword list so single-token retrieval works."""
    parsed = _parse(
        "Does Cortex XSIAM provide XDR Pro analytics natively?"
    )
    extracted = extract_constraints(parsed, ontology, aliases)
    normalized = normalize_claim(extracted, aliases, ontology)
    query = build_query(normalized, product_scope=["xsiam"])
    kw_lower = {k.lower() for k in query.keywords}
    # canonical underscored form, raw label, AND its tokenisation
    assert "xdr_pro" in kw_lower
    assert "xdr pro" in kw_lower
    assert "xdr" in kw_lower
    assert "pro" in kw_lower


def test_generic_subjects_do_not_register_as_unresolved(
    ontology, aliases,
):
    """Templated requirements often start with capitalised generic
    subjects (System, Platform, Rozwiązanie). These must not trip
    the unresolved-domain-term detector and short-circuit calibrate
    to inconclusive(unresolved_terms)."""
    for text, lang in [
        ("System shall provide UEBA natively.", "en"),
        ("Platform shall include SOAR module.", "en"),
        ("System musi natywnie zapewniać UEBA.", "pl"),
        ("Platforma musi obejmować moduł SOAR.", "pl"),
        ("Rozwiązanie musi wspierać UEBA.", "pl"),
    ]:
        parsed = _parse(text, lang)
        extracted = extract_constraints(parsed, ontology, aliases)
        # Generic subject MUST NOT appear in unresolved_terms
        assert not any(
            term.lower() in {"system", "platform", "platforma",
                             "rozwiązanie"}
            for term in extracted.unresolved_terms
        ), (
            f"generic subject leaked into unresolved_terms for "
            f"{text!r}: got {extracted.unresolved_terms!r}"
        )


def test_real_unresolved_acronym_still_caught(ontology, aliases):
    """The stopword fix must NOT make us blind to genuinely
    unresolved acronyms — FROBNICATOR isn't a known term and must
    still flag."""
    parsed = _parse("System shall support FROBNICATOR.")
    extracted = extract_constraints(parsed, ontology, aliases)
    assert "FROBNICATOR" in extracted.unresolved_terms
    # And generic 'System' did NOT leak in
    assert "System" not in extracted.unresolved_terms
