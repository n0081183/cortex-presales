"""Unit tests for Stage 7 sentence-boundary awareness and capability
resolution (Wave A #2 and #3).
"""
from datetime import timezone

import pytest

from cortex_ir.chunk import Chunk
from cortex_ir.types import new_run_id, utcnow
from cortex_pipeline.ir import RankedChunk, RankedEvidence, RetrievalQuery
from cortex_pipeline.stages.extract import extract_constraints
from cortex_pipeline.stages.extract_evidence import (
    _split_into_sentences, _resolve_capability, extract_evidence,
)
from cortex_pipeline.stages.normalize import normalize_claim
from cortex_pipeline.stages.parse import parse_requirement


def _make_chunk(text: str) -> Chunk:
    cid = Chunk.compute_id(publication_id="pub-1", topic_id="t1",
                           char_offset_start=0, char_offset_end=len(text),
                           text=text)
    return Chunk(
        chunk_id=cid, publication_id="pub-1", topic_id="t1",
        product_id="xsiam",
        source_url="https://docs-cortex.paloaltonetworks.com/r/pub-1",
        language="en", text=text,
        char_offset_start=0, char_offset_end=len(text),
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(), breadcrumb=["XSIAM"],
    )


def _wrap(chunk: Chunk, normalized, aliases):
    rc = RankedChunk(chunk_id=chunk.chunk_id, rerank_score=0.7,
                     fused_retrieval_score=0.5, rank=1)
    q = RetrievalQuery(
        text=normalized.extracted.parsed.raw_text,
        keywords=[], product_filter=["xsiam"],
        language="en", top_k_dense=10, top_k_lexical=10,
    )
    return RankedEvidence(query=q, ranked=[rc], chunks={chunk.chunk_id: chunk})


# ─── Sentence splitter ─────────────────────────────────────────────

def test_split_into_sentences_basic():
    text = "XSIAM supports UEBA. We do not have a deployment yet."
    s = _split_into_sentences(text)
    assert len(s) == 2
    assert s[0][2].strip() == "XSIAM supports UEBA."
    assert s[1][2].strip() == "We do not have a deployment yet."


def test_split_into_sentences_preserves_offsets():
    text = "A. B. C."
    s = _split_into_sentences(text)
    for start, end, sent in s:
        assert text[start:end] == sent


def test_split_into_sentences_empty():
    assert _split_into_sentences("") == []
    assert _split_into_sentences("   \n  ") == []


# ─── Wave A #2: window cannot cross sentence boundary ──────────────

def test_negation_in_next_sentence_does_not_create_negative_claim(
    ontology, aliases,
):
    """The canonical Wave A #2 test: positive claim in sentence A and
    'not' in sentence B must NOT produce a negative claim in A."""
    text = "XSIAM natively supports UEBA. We do not have a deployment yet."
    chunk = _make_chunk(text)
    parsed = parse_requirement(new_run_id(),
                               "Does XSIAM provide UEBA?", "en")
    extracted = extract_constraints(parsed, ontology, aliases)
    normalized = normalize_claim(extracted, aliases, ontology)
    ranked = _wrap(chunk, normalized, aliases)

    claims = extract_evidence(ranked, normalized, aliases)
    rule_ids = [c.rule_id for c in claims]
    assert "explicit_negation_en" not in rule_ids, (
        f"sentence-boundary leakage: got rules {rule_ids}"
    )
    assert "native_support_en" in rule_ids


def test_each_claim_records_sentence_index(ontology, aliases):
    text = "XSIAM natively supports UEBA. XSIAM also supports SOAR playbooks."
    chunk = _make_chunk(text)
    parsed = parse_requirement(new_run_id(),
                               "Does XSIAM provide capabilities?", "en")
    extracted = extract_constraints(parsed, ontology, aliases)
    normalized = normalize_claim(extracted, aliases, ontology)
    ranked = _wrap(chunk, normalized, aliases)

    claims = extract_evidence(ranked, normalized, aliases)
    indices = {c.sentence_index for c in claims}
    assert 0 in indices or 1 in indices
    assert all(i in (0, 1) for i in indices)


# ─── Wave A #3: capability resolution ──────────────────────────────

def test_resolve_capability_picks_longest_match(aliases):
    text = "XSIAM natively supports UEBA out of the box"
    cap = _resolve_capability(text, aliases)
    assert cap == "ueba"


def test_resolve_capability_returns_none_for_unrecognized(aliases):
    cap = _resolve_capability("XSIAM supports unicorns and rainbows", aliases)
    assert cap is None


def test_resolve_capability_is_case_insensitive(aliases):
    assert _resolve_capability("supports UEBA", aliases) == "ueba"
    assert _resolve_capability("supports ueba", aliases) == "ueba"


def test_evidence_claim_carries_canonical_capability(ontology, aliases):
    text = "Cortex XSIAM natively supports UEBA out of the box."
    chunk = _make_chunk(text)
    parsed = parse_requirement(new_run_id(),
                               "Does XSIAM provide UEBA?", "en")
    extracted = extract_constraints(parsed, ontology, aliases)
    normalized = normalize_claim(extracted, aliases, ontology)
    ranked = _wrap(chunk, normalized, aliases)
    claims = extract_evidence(ranked, normalized, aliases)
    assert claims, "expected at least one claim"
    caps = {c.canonical_capability for c in claims}
    assert "ueba" in caps
