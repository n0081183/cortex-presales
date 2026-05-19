"""Wave C: per-stage timeout tests.

Validates:
  - StageTimeout fires when a stage exceeds its budget
  - The orchestrator catches StageTimeout and emits an
    inconclusive(low_confidence) verdict tagged with the stage name
  - timeout=None / <=0 disables the timeout
"""
from __future__ import annotations

import time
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
from cortex_pipeline.timeouts import StageTimeout, with_timeout

REPO_ROOT = Path(__file__).resolve().parents[1]
ALIASES_YAML = REPO_ROOT / "corpus" / "aliases.yaml"
ONTOLOGY_YAML = REPO_ROOT / "corpus" / "ontology" / "cortex.yaml"
MANIFEST_SQL = REPO_ROOT / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
AUDIT_SQL = REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql"


# ─── Unit tests for with_timeout ──────────────────────────────────


def test_with_timeout_returns_value_under_budget():
    """Fast function returns its value normally."""
    result = with_timeout(lambda: 42, timeout=1.0, stage_name="fast")
    assert result == 42


def test_with_timeout_fires_when_exceeded():
    """Slow function raises StageTimeout when over budget."""
    def slow():
        time.sleep(0.5)
        return "never returned"

    with pytest.raises(StageTimeout) as exc:
        with_timeout(slow, timeout=0.05, stage_name="slow")
    assert exc.value.stage_name == "slow"
    assert exc.value.timeout == 0.05


def test_with_timeout_none_disables():
    """timeout=None runs synchronously without a worker."""
    result = with_timeout(lambda: 7, timeout=None, stage_name="x")
    assert result == 7


def test_with_timeout_zero_disables():
    result = with_timeout(lambda: 7, timeout=0, stage_name="x")
    assert result == 7


def test_with_timeout_propagates_exceptions():
    """A stage that raises should surface the original exception,
    not StageTimeout."""
    def boom():
        raise ValueError("genuine error from the stage")

    with pytest.raises(ValueError, match="genuine error"):
        with_timeout(boom, timeout=1.0, stage_name="boom")


# ─── Integration: orchestrator fails closed on stage timeout ──────


def _seed_engine(tmp_path: Path, config: VerifyConfig) -> VerifyEngine:
    manifest = ManifestStore.open(tmp_path / "manifest.sqlite", MANIFEST_SQL)
    audit = AuditWriter.open(tmp_path / "audit.sqlite", AUDIT_SQL)
    manifest.upsert_document(DocumentRecord(
        publication_id="t1", product_id="xsiam", title="t",
        source_url="https://docs-cortex.paloaltonetworks.com/r/t1",
        local_path="xsiam/t1.html", state="indexed",
        last_synced_at=utcnow(),
    ))
    text = "Cortex XSIAM natively supports UEBA out of the box."
    chunks = [Chunk(
        chunk_id=Chunk.compute_id(
            publication_id="t1", topic_id="t",
            char_offset_start=0, char_offset_end=len(text), text=text,
        ),
        publication_id="t1", topic_id="t", product_id="xsiam",
        source_url="https://docs-cortex.paloaltonetworks.com/r/t1",
        language="en", text=text,
        char_offset_start=0, char_offset_end=len(text),
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(), breadcrumb=["Cortex XSIAM"],
    )]
    manifest.upsert_chunks(chunks)
    idx = InMemoryIndex(); idx.index(chunks)
    return VerifyEngine(
        ontology=load_ontology(ONTOLOGY_YAML),
        aliases=load_aliases(ALIASES_YAML),
        dense=InMemoryDense(idx=idx),
        lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(),
        manifest=manifest, audit=audit, config=config,
    )


def test_orchestrator_fails_closed_on_extract_evidence_timeout(
    tmp_path: Path, monkeypatch,
):
    """Patch extract_evidence to sleep > timeout; expect orchestrator
    to surface inconclusive(low_confidence) with stage-tagged reason."""
    import cortex_pipeline.orchestrator as orch_mod

    def slow_extract(*args, **kwargs):
        time.sleep(0.3)
        return []  # pragma: no cover (never reached)

    monkeypatch.setattr(orch_mod, "extract_evidence", slow_extract)

    config = VerifyConfig(stage_timeout_extract_evidence=0.05)
    engine = _seed_engine(tmp_path, config)
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    assert out.result.overall_support_kind == "inconclusive"
    assert out.result.requires_dc_review is True
    pp = out.result.per_product[0]
    assert pp.support_kind == "inconclusive"
    # The downgrade reason names the offending stage.
    assert any("extract_evidence" in r for r in pp.downgrade_reasons), \
        f"downgrade_reasons should mention extract_evidence; got {pp.downgrade_reasons!r}"


def test_orchestrator_passes_through_when_no_timeout_fires(tmp_path: Path):
    """With generous timeouts, the pipeline produces the normal verdict."""
    config = VerifyConfig()  # production defaults
    engine = _seed_engine(tmp_path, config)
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    assert out.result.overall_support_kind == "native"
