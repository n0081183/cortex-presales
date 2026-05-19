"""End-to-end tests for the VerifyEngine.

Wave A changes:
  - Production confidence threshold used in tests; the
    confirmed-unsupported floor (#6) is what enables the negation path
    to clear this bar.
  - Scope-mismatch is exercised explicitly.
  - Audit log behaviour validated for both the full pipeline and the
    short-circuit path.

Wave C: production threshold lowered to 0.45 alongside the Bayesian
posterior switch in calibrate.py — the posterior scale is different
from the Wave A weighted sum, so the decision boundary is recalibrated.
"""
from pathlib import Path

import pytest

from cortex_audit.writer import AuditWriter
from cortex_corpus.manifest import ManifestStore
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow
from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

REPO_ROOT = Path(__file__).resolve().parents[3]


def _build_engine(tmp_path: Path, ontology, aliases,
                  texts: list[tuple[str, str, str]],
                  threshold: float = 0.45,  # Wave C: Bayesian posterior scale
                  ) -> VerifyEngine:
    manifest = ManifestStore.open(
        tmp_path / "manifest.sqlite",
        REPO_ROOT / "packages/corpus/src/cortex_corpus/schema/manifest.sql",
    )
    audit = AuditWriter.open(
        tmp_path / "audit.sqlite",
        REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql",
    )
    docs = {}
    for pid, prod, _ in texts:
        if pid in docs: continue
        docs[pid] = DocumentRecord(
            publication_id=pid, product_id=prod,
            title=f"{prod} docs",
            source_url=f"https://docs-cortex.paloaltonetworks.com/r/{pid}",
            local_path=f"{prod}/{pid}.html", state="indexed",
            last_synced_at=utcnow(),
        )
    for d in docs.values():
        manifest.upsert_document(d)
    chunks: list[Chunk] = []
    for i, (pid, prod, text) in enumerate(texts):
        c = Chunk(
            chunk_id=Chunk.compute_id(
                publication_id=pid, topic_id=f"t{i}",
                char_offset_start=i * 1000,
                char_offset_end=i * 1000 + len(text), text=text,
            ),
            publication_id=pid, topic_id=f"t{i}", product_id=prod,
            source_url=f"https://docs-cortex.paloaltonetworks.com/r/{pid}",
            language="en", text=text,
            char_offset_start=i * 1000,
            char_offset_end=i * 1000 + len(text),
            content_sha256=Chunk.compute_content_sha(text),
            created_at=utcnow(),
            breadcrumb=[prod.upper(), "Features"],
        )
        chunks.append(c)
    manifest.upsert_chunks(chunks)
    idx = InMemoryIndex(); idx.index(chunks)
    return VerifyEngine(
        ontology=ontology, aliases=aliases,
        dense=InMemoryDense(idx=idx),
        lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(),
        manifest=manifest, audit=audit,
        config=VerifyConfig(
            top_k_dense=20, top_k_lexical=20, rerank_top_k=10,
            confidence_inconclusive_below=threshold,
        ),
    )


def test_e2e_clean_corpus_native_support(tmp_path: Path, ontology, aliases):
    """Single-topic corpus -> clean native verdict at 0.55 threshold."""
    engine = _build_engine(tmp_path, ontology, aliases, [
        ("xsiam-001", "xsiam",
         "Cortex XSIAM natively supports UEBA out of the box. "
         "User and entity behaviour analytics is built into the platform."),
        ("xsiam-002", "xsiam",
         "UEBA is built into XSIAM. No additional integration required."),
    ])
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    xsiam = next(pp for pp in out.result.per_product if pp.product_id == "xsiam")
    assert xsiam.support_kind in ("native", "bundle")
    assert len(xsiam.citations) >= 1


def test_e2e_mixed_corpus_about_different_capabilities_no_contradiction(
    tmp_path: Path, ontology, aliases,
):
    """Wave A #3: native(UEBA) + unsupported(z/OS) for same product is NOT
    a contradiction — different capabilities."""
    engine = _build_engine(tmp_path, ontology, aliases, [
        ("xsiam-001", "xsiam",
         "Cortex XSIAM natively supports UEBA out of the box."),
        ("xsiam-002", "xsiam",
         "XSIAM does not support deployment on legacy z/OS mainframes."),
    ])
    out = engine.verify(
        input_text="Does XSIAM provide UEBA?",
        language="en", product_scope=["xsiam"],
    )
    xsiam = next(pp for pp in out.result.per_product if pp.product_id == "xsiam")
    # Should NOT be inconclusive(contradictions) — the two claims are
    # about different capabilities. UEBA verdict should win cleanly.
    if xsiam.support_kind == "inconclusive":
        # Acceptable only if reason is something other than contradictions.
        assert not any("contradiction" in r.lower()
                       for r in xsiam.downgrade_reasons)


def test_e2e_no_evidence_returns_no_evidence_inconclusive(
    tmp_path: Path, ontology, aliases,
):
    engine = _build_engine(tmp_path, ontology, aliases, [])
    out = engine.verify(
        input_text="Does XSIAM support quantum-key rotation on FPGAs?",
        language="en", product_scope=["xsiam"],
    )
    xsiam = next(pp for pp in out.result.per_product if pp.product_id == "xsiam")
    assert xsiam.support_kind == "inconclusive"
    assert any("no chunks" in r.lower() for r in xsiam.downgrade_reasons)
    assert out.result.requires_dc_review is True


def test_e2e_unresolved_terminology_forces_inconclusive(
    tmp_path: Path, ontology, aliases,
):
    engine = _build_engine(tmp_path, ontology, aliases, [
        ("xsiam-001", "xsiam",
         "Cortex XSIAM natively supports UEBA out of the box."),
    ])
    out = engine.verify(
        input_text="Does XSIAM integrate with the FooBar Quantum Engine?",
        language="en", product_scope=["xsiam"],
    )
    xsiam = next(pp for pp in out.result.per_product if pp.product_id == "xsiam")
    assert xsiam.support_kind == "inconclusive"
    assert any("FooBar" in r or "Quantum" in r for r in xsiam.downgrade_reasons)
    assert out.result.requires_dc_review is True


def test_e2e_confirmed_unsupported_at_production_threshold(
    tmp_path: Path, ontology, aliases,
):
    """Wave A #6: explicit negation must clear the 0.55 threshold.

    The confirmed-unsupported floor (0.65) is what enables this — without
    it, the linear formula plus polarity-aware coverage zero drops
    confidence below threshold and we'd downgrade to inconclusive.
    """
    engine = _build_engine(tmp_path, ontology, aliases, [
        ("xsiam-001", "xsiam",
         "Cortex XSIAM does not support deployment on IBM z/OS. "
         "This platform is not supported by the endpoint agent."),
    ])
    out = engine.verify(
        input_text="Does XSIAM support z/OS?",
        language="en", product_scope=["xsiam"],
    )
    xsiam = next(pp for pp in out.result.per_product if pp.product_id == "xsiam")
    assert xsiam.support_kind == "unsupported", (
        f"expected unsupported at threshold 0.55, got {xsiam.support_kind} "
        f"with confidence {xsiam.confidence}"
    )
    assert xsiam.confidence >= 0.55
    assert len(xsiam.citations) >= 1
    assert out.result.requires_dc_review is True


def test_e2e_scope_mismatch_short_circuits(
    tmp_path: Path, ontology, aliases,
):
    """Wave A #4: requirement mentioning XDR with scope=[xsiam] returns
    inconclusive(scope_mismatch), not an XSIAM verdict."""
    engine = _build_engine(tmp_path, ontology, aliases, [
        ("xsiam-001", "xsiam",
         "Cortex XSIAM natively supports UEBA out of the box."),
    ])
    out = engine.verify(
        input_text="Does Cortex XDR support endpoint isolation?",
        language="en", product_scope=["xsiam"],
    )
    xsiam = next(pp for pp in out.result.per_product if pp.product_id == "xsiam")
    assert xsiam.support_kind == "inconclusive"
    assert any("not in requested scope" in r for r in xsiam.downgrade_reasons)
    # No citations: we never retrieved anything.
    assert len(xsiam.citations) == 0
    assert out.result.requires_dc_review is True


def test_e2e_markdown_carries_dc_banner_when_required(
    tmp_path: Path, ontology, aliases,
):
    engine = _build_engine(tmp_path, ontology, aliases, [])
    out = engine.verify(
        input_text="Does XSIAM support quantum-key rotation?",
        language="en", product_scope=["xsiam"],
    )
    assert "Domain Consultant" in out.markdown
    assert "Overall verdict" in out.markdown


def test_e2e_audit_log_records_every_stage(tmp_path: Path, ontology, aliases):
    from cortex_audit.reader import AuditReader
    engine = _build_engine(tmp_path, ontology, aliases, [
        ("xsiam-001", "xsiam", "XSIAM supports UEBA natively."),
    ])
    out = engine.verify(
        input_text="Does XSIAM support UEBA?",
        language="en", product_scope=["xsiam"],
    )
    reader = AuditReader.open(
        engine.audit.db_path,
        REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql",
    )
    stages = [row.stage for row in reader.get_run(out.result.run_id)]
    for s in ["parse", "extract", "normalize", "query", "retrieve",
              "rerank", "extract_evidence", "rule_validate",
              "contradiction_scan", "calibrate", "analysis_result"]:
        assert s in stages, f"audit log missing stage: {s}"


def test_e2e_scope_mismatch_audit_log_has_short_circuit_marker(
    tmp_path: Path, ontology, aliases,
):
    """Audit log records the scope_mismatch short-circuit explicitly."""
    from cortex_audit.reader import AuditReader
    engine = _build_engine(tmp_path, ontology, aliases, [])
    out = engine.verify(
        input_text="Does XDR support EDR?",
        language="en", product_scope=["xsiam"],
    )
    reader = AuditReader.open(
        engine.audit.db_path,
        REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql",
    )
    stages = [row.stage for row in reader.get_run(out.result.run_id)]
    assert "parse" in stages
    assert "extract" in stages
    assert "normalize" in stages
    assert "scope_mismatch" in stages
    assert "calibrate" in stages
    # Stages 4-9 must NOT have been run.
    assert "query" not in stages
    assert "retrieve" not in stages
    assert "extract_evidence" not in stages


def test_e2e_audit_log_does_not_contain_no_op_polarity_rules(
    tmp_path: Path, ontology, aliases,
):
    """Wave A #9: rule_validate only logs applications with effect."""
    from cortex_audit.reader import AuditReader
    engine = _build_engine(tmp_path, ontology, aliases, [
        ("xsiam-001", "xsiam", "XSIAM supports UEBA natively."),
    ])
    out = engine.verify(
        input_text="Does XSIAM support UEBA?",
        language="en", product_scope=["xsiam"],
    )
    reader = AuditReader.open(
        engine.audit.db_path,
        REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql",
    )
    rows = reader.get_run(out.result.run_id)
    rule_validate_rows = [r for r in rows if r.stage == "rule_validate"]
    assert len(rule_validate_rows) == 1
    payload = rule_validate_rows[0].ir()
    # by_rule must not contain noise-only rule ids.
    assert "polarity_align" not in payload.get("by_rule", {})
    assert "polarity_neutral_question" not in payload.get("by_rule", {})
