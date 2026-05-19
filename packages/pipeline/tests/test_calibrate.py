"""Wave A unit tests for calibrate stage: citations, polarity coverage,
confirmed-unsupported floor, scope-mismatch helper.
"""
from cortex_ir.chunk import Chunk
from cortex_ir.types import utcnow
from cortex_pipeline.ir import (
    CalibrationOutput, EvidenceClaim, NormalizedClaim, RankedEvidence,
    RetrievalQuery, make_claim_id,
)
from cortex_pipeline.stages.calibrate import (
    _build_citations, _coverage_score, calibrate_verdicts,
    make_scope_mismatch_output,
)
from cortex_pipeline.stages.extract import extract_constraints
from cortex_pipeline.stages.normalize import normalize_claim
from cortex_pipeline.stages.parse import parse_requirement
from cortex_ir.types import new_run_id


_CHUNK_ID = "a" * 64


def _make_chunk(text: str) -> Chunk:
    cid = Chunk.compute_id(publication_id="p", topic_id="t",
                           char_offset_start=0, char_offset_end=len(text),
                           text=text)
    return Chunk(
        chunk_id=cid, publication_id="p", topic_id="t",
        product_id="xsiam",
        source_url="https://docs.example/r/p",
        language="en", text=text,
        char_offset_start=0, char_offset_end=len(text),
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(), breadcrumb=["XSIAM"],
    )


def _claim(chunk_id, matched_text, char_start, char_end,
           polarity="positive", rule_id="native_support_en",
           support_hint="native"):
    return EvidenceClaim(
        claim_id=make_claim_id(chunk_id, rule_id, matched_text),
        chunk_id=chunk_id, rule_id=rule_id,
        matched_text=matched_text,
        matched_char_start=char_start, matched_char_end=char_end,
        sentence_index=0, polarity=polarity, support_hint=support_hint,
        product_mentioned="xsiam", canonical_capability="ueba",
        version_mentions=[], platform_mentions=[],
        rerank_score=0.7,
    )


# ─── Wave A #5: citation excerpts from chunk_text ──────────────────

def test_citation_excerpt_is_sentence_aligned_not_truncated_window():
    chunk = _make_chunk(
        "Cortex XSIAM natively supports UEBA out of the box. "
        "This includes user and entity behaviour analytics."
    )
    # Tight window that starts mid-sentence and ends mid-word would be
    # a bad excerpt. Test that the citation snaps to sentence boundaries.
    claim = _claim(
        chunk.chunk_id,
        matched_text="natively supports UEBA",
        char_start=14, char_end=35,
    )
    cites = _build_citations([claim], {chunk.chunk_id: chunk}, limit=1)
    assert len(cites) == 1
    excerpt = cites[0].excerpt
    # The excerpt MUST start with a capital letter (sentence start) and
    # end with terminal punctuation (sentence end).
    assert excerpt[0].isupper(), f"excerpt starts with non-uppercase: {excerpt!r}"
    assert excerpt.rstrip()[-1] in ".!?", f"excerpt doesn't end at sentence: {excerpt!r}"
    # The matched_span must be preserved for traceability.
    assert cites[0].matched_span == (14, 35)


def test_citation_excerpt_no_leading_punctuation():
    chunk = _make_chunk(
        "Some preamble text. XSIAM natively supports UEBA in the platform. "
        "And more text after."
    )
    # Matched span is in the middle sentence.
    start = chunk.text.find("natively")
    end = chunk.text.find("platform") + len("platform")
    claim = _claim(
        chunk.chunk_id,
        matched_text=chunk.text[start:end],
        char_start=start, char_end=end,
    )
    cites = _build_citations([claim], {chunk.chunk_id: chunk}, limit=1)
    excerpt = cites[0].excerpt
    # Must not start with comma, period, or other punctuation.
    assert not excerpt.lstrip().startswith(("," , ".", "!", "?", ";", ":"))
    # And must not end mid-word.
    assert not excerpt.rstrip().endswith(("a", "the", "of"))


# ─── Wave A #7: polarity-aware coverage ────────────────────────────

def test_polarity_aware_coverage_excludes_negatives_for_positive_ask(
    ontology, aliases,
):
    """Requirement asks 'does X support Y?'; corpus has only negative
    claims about Y. Coverage of Y should be 0, not 1."""
    parsed = parse_requirement(new_run_id(),
                               "Does XSIAM support UEBA?", "en")
    extracted = extract_constraints(parsed, ontology, aliases)
    normalized = normalize_claim(extracted, aliases, ontology)
    # Synthetic negative-only claim about UEBA.
    chunk = _make_chunk("XSIAM does not support UEBA at this time.")
    neg_claim = _claim(
        chunk.chunk_id, matched_text="does not support UEBA",
        char_start=6, char_end=27,
        polarity="negative", rule_id="explicit_negation_en",
        support_hint="unsupported",
    )
    coverage = _coverage_score(normalized, [neg_claim])
    assert coverage == 0.0, (
        f"polarity-aware coverage should be 0 (negative-only evidence for "
        f"a positive ask), got {coverage}"
    )


def test_polarity_aware_coverage_counts_positives_for_positive_ask(
    ontology, aliases,
):
    parsed = parse_requirement(new_run_id(),
                               "Does XSIAM support UEBA?", "en")
    extracted = extract_constraints(parsed, ontology, aliases)
    normalized = normalize_claim(extracted, aliases, ontology)
    chunk = _make_chunk("XSIAM natively supports UEBA out of the box.")
    pos_claim = _claim(
        chunk.chunk_id, matched_text="natively supports UEBA",
        char_start=6, char_end=28,
        polarity="positive", rule_id="native_support_en",
        support_hint="native",
    )
    coverage = _coverage_score(normalized, [pos_claim])
    assert coverage > 0.0


# ─── Wave A: scope-mismatch helper output ──────────────────────────

def test_make_scope_mismatch_output_emits_inconclusive_per_product():
    out = make_scope_mismatch_output(
        product_scope=["xsiam", "xdr"],
        mentioned_products=["xsoar"],
    )
    assert isinstance(out, CalibrationOutput)
    assert out.overall_support_kind == "inconclusive"
    assert out.requires_dc_review is True
    assert len(out.per_product) == 2
    for r in out.per_product:
        assert r.support_kind == "inconclusive"
        assert r.inconclusive_reason == "scope_mismatch"
        assert "xsoar" in " ".join(r.downgrade_reasons)
