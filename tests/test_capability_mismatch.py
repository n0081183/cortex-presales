"""Wave E item 5: capability-mismatch gate tests.

Verifies that the gate:
  1. Fires when requirement and evidence capabilities are disjoint
     AND there's no shared content vocabulary.
  2. Does NOT fire when capabilities are disjoint but the evidence
     text still mentions a content token from the requirement.
  3. Does NOT fire when capabilities are shared.
  4. Token-overlap helper filters predicate verbs and product names
     correctly.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import load_ontology
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow
from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine
from cortex_pipeline.stages.calibrate import (
    _any_token_in_text, _content_tokens,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


# ─── _content_tokens unit ─────────────────────────────────────────


def test_content_tokens_strips_stopwords_and_products():
    out = _content_tokens("Does Cortex XSIAM provide EDR?")
    # 'does', 'cortex', 'xsiam', 'provide' all in stopword list.
    # 'edr' is content.
    assert "edr" in out
    assert "xsiam" not in out
    assert "cortex" not in out
    assert "provide" not in out
    assert "does" not in out


def test_content_tokens_handles_polish():
    out = _content_tokens("Czy Cortex XSIAM obsługuje EDR?")
    assert "edr" in out
    # 'obsługuje' is in the stopword list (Polish predicate verb).
    assert "obsługuje" not in out
    assert "czy" not in out


def test_content_tokens_keeps_capability_words():
    out = _content_tokens("Does XSIAM provide UEBA and SOAR playbooks natively?")
    assert "ueba" in out
    assert "soar" in out
    assert "playbooks" in out
    # 'natively' stopworded.
    assert "natively" not in out


def test_any_token_in_text_substring_matches_inflections():
    """'playbook' should match 'playbooks' — substring, not word-boundary."""
    assert _any_token_in_text({"playbook"}, "xsiam supports playbooks daily")


def test_any_token_in_text_no_match():
    assert not _any_token_in_text(
        {"edr", "dlp"}, "cortex xsiam supports ueba natively"
    )


def test_any_token_in_text_empty_sets():
    assert not _any_token_in_text(set(), "anything")
    assert not _any_token_in_text({"a"}, "")


# ─── Integration through VerifyEngine ──────────────────────────────


def _build_engine(tmp_path: Path, chunks: list[Chunk]) -> VerifyEngine:
    manifest_sql = (REPO_ROOT
                    / "packages/corpus/src/cortex_corpus/schema/manifest.sql")
    audit_sql = (REPO_ROOT
                 / "packages/audit/src/cortex_audit/schema/audit.sql")
    manifest = ManifestStore.open(tmp_path / "m.sqlite", manifest_sql)
    audit = AuditWriter.open(tmp_path / "a.sqlite", audit_sql)
    # Document records for each unique publication.
    seen: set[str] = set()
    for c in chunks:
        if c.publication_id in seen:
            continue
        seen.add(c.publication_id)
        manifest.upsert_document(DocumentRecord(
            publication_id=c.publication_id, product_id=c.product_id,
            title="t",
            source_url=f"https://docs-cortex.paloaltonetworks.com/r/{c.publication_id}",
            local_path=f"{c.product_id}/{c.publication_id}.html",
            state="indexed", last_synced_at=utcnow(),
        ))
    manifest.upsert_chunks(chunks)
    idx = InMemoryIndex()
    idx.index(chunks)
    return VerifyEngine(
        ontology=load_ontology(REPO_ROOT / "corpus/ontology/cortex.yaml"),
        aliases=load_aliases(REPO_ROOT / "corpus/aliases.yaml"),
        dense=InMemoryDense(idx=idx), lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(), manifest=manifest, audit=audit,
        config=VerifyConfig(),
    )


def _chunk(pub: str, prod: str, text: str, language: str = "en") -> Chunk:
    return Chunk(
        chunk_id=Chunk.compute_id(
            publication_id=pub, topic_id="t",
            char_offset_start=0, char_offset_end=len(text), text=text,
        ),
        publication_id=pub, topic_id="t", product_id=prod,
        source_url=f"https://docs-cortex.paloaltonetworks.com/r/{pub}",
        language=language, text=text,
        char_offset_start=0, char_offset_end=len(text),
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(), breadcrumb=["Cortex"],
    )


def test_gate_fires_when_capability_truly_mismatched(tmp_path: Path):
    """Requirement asks about EDR; corpus describes UEBA. No content
    overlap — gate must fire."""
    engine = _build_engine(tmp_path, [
        _chunk("ueba_doc", "xsiam",
               "Cortex XSIAM natively supports UEBA out of the box."),
    ])
    out = engine.verify(
        input_text="Does Cortex XSIAM provide EDR?",
        language="en", product_scope=["xsiam"],
    )
    pp = out.result.per_product[0]
    assert pp.support_kind == "inconclusive"
    assert any("evidence is about" in r for r in pp.downgrade_reasons), (
        f"expected capability_mismatch downgrade reason; got {pp.downgrade_reasons!r}"
    )


def test_gate_does_not_fire_when_capabilities_overlap(tmp_path: Path):
    """Requirement asks about UEBA; corpus describes UEBA. Same
    capability — gate must not fire (verdict should be native)."""
    engine = _build_engine(tmp_path, [
        _chunk("ueba_doc", "xsiam",
               "Cortex XSIAM natively supports UEBA out of the box."),
    ])
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA?",
        language="en", product_scope=["xsiam"],
    )
    pp = out.result.per_product[0]
    assert pp.support_kind == "native"


def test_gate_does_not_fire_when_text_overlap_saves_it(tmp_path: Path):
    """Requirement and evidence map to different canonical capabilities
    (integration_required vs soar_playbook), but share the content
    token 'playbooks'. Gate must not fire."""
    engine = _build_engine(tmp_path, [
        _chunk("xsoar_int", "xsiam",
               "Cortex XSIAM requires integration with Cortex XSOAR to "
               "enable advanced playbooks. Customers must add the integration."),
    ])
    out = engine.verify(
        input_text=(
            "Can Cortex XSIAM add advanced playbooks via integration "
            "with Cortex XSOAR?"
        ),
        language="en", product_scope=["xsiam"],
    )
    pp = out.result.per_product[0]
    joined = " ".join(pp.downgrade_reasons).lower()
    assert "evidence is about" not in joined, (
        f"gate should be suppressed by content overlap; "
        f"downgrade_reasons={pp.downgrade_reasons!r}"
    )


def test_gate_fires_polish_variant(tmp_path: Path):
    """Polish capability cross-talk — predicate verb 'obsługuje' is
    stopworded so it doesn't accidentally satisfy the overlap check."""
    engine = _build_engine(tmp_path, [
        _chunk("ueba_pl", "xsiam",
               "Cortex XSIAM natywnie obsługuje UEBA od ręki.",
               language="pl"),
    ])
    out = engine.verify(
        input_text="Czy Cortex XSIAM obsługuje EDR?",
        language="pl", product_scope=["xsiam"],
    )
    pp = out.result.per_product[0]
    assert pp.support_kind == "inconclusive"
    assert any("evidence is about" in r for r in pp.downgrade_reasons)


def test_gate_does_not_fire_on_empty_corpus(tmp_path: Path):
    """No evidence for the asked product → no_evidence gate fires
    first. The capability-mismatch gate requires non-empty claims.
    UEBA is used (rather than DLP) so the unresolved_terms gate
    doesn't short-circuit first."""
    engine = _build_engine(tmp_path, [
        _chunk("unrelated_doc", "xdr",
               "Cortex XDR provides endpoint protection."),
    ])
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA?",
        language="en", product_scope=["xsiam"],
    )
    pp = out.result.per_product[0]
    assert pp.support_kind == "inconclusive"
    joined = " ".join(pp.downgrade_reasons).lower()
    # The product-scoped retrieval finds no xsiam chunks → no_evidence,
    # NOT capability_mismatch (which requires evidence claims to exist).
    assert "evidence is about" not in joined
