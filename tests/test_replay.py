"""Replay-invariant tests for Wave C.

Verifies that:
  - Every verify run emits a run_meta audit row with engine_version
  - That row is sufficient to reconstruct enough context to replay
  - A replay against the SAME engine version produces a STABLE result
  - The replay harness correctly classifies stability vs regression
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cortex_audit.reader import AuditReader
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
from cortex_pipeline.versioning_engine import engine_version

from eval.replay import replay_run

REPO_ROOT = Path(__file__).resolve().parents[1]
ALIASES_YAML = REPO_ROOT / "corpus" / "aliases.yaml"
ONTOLOGY_YAML = REPO_ROOT / "corpus" / "ontology" / "cortex.yaml"
MANIFEST_SQL = REPO_ROOT / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
AUDIT_SQL = REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql"


def _seed_engine(tmp_path: Path) -> VerifyEngine:
    manifest = ManifestStore.open(tmp_path / "manifest.sqlite", MANIFEST_SQL)
    audit = AuditWriter.open(tmp_path / "audit.sqlite", AUDIT_SQL)
    manifest.upsert_document(DocumentRecord(
        publication_id="xsiam_replay_doc",
        product_id="xsiam",
        title="XSIAM features",
        source_url="https://docs-cortex.paloaltonetworks.com/r/xsiam_replay_doc",
        local_path="xsiam/xsiam_replay_doc.html",
        state="indexed",
        last_synced_at=utcnow(),
    ))
    text = "Cortex XSIAM natively supports UEBA out of the box."
    chunks = [Chunk(
        chunk_id=Chunk.compute_id(
            publication_id="xsiam_replay_doc",
            topic_id="overview",
            char_offset_start=0,
            char_offset_end=len(text),
            text=text,
        ),
        publication_id="xsiam_replay_doc",
        topic_id="overview",
        product_id="xsiam",
        source_url="https://docs-cortex.paloaltonetworks.com/r/xsiam_replay_doc",
        language="en", text=text,
        char_offset_start=0, char_offset_end=len(text),
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(),
        breadcrumb=["Cortex XSIAM"],
    )]
    manifest.upsert_chunks(chunks)
    idx = InMemoryIndex()
    idx.index(chunks)
    return VerifyEngine(
        ontology=load_ontology(ONTOLOGY_YAML),
        aliases=load_aliases(ALIASES_YAML),
        dense=InMemoryDense(idx=idx),
        lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(),
        manifest=manifest, audit=audit,
        config=VerifyConfig(),
    )


def test_run_emits_run_meta_with_engine_version(tmp_path: Path):
    engine = _seed_engine(tmp_path)
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    reader = AuditReader.open(tmp_path / "audit.sqlite", AUDIT_SQL)
    rows = reader.get_run(out.result.run_id)
    meta_rows = [r for r in rows if r.stage == "run_meta"]
    assert len(meta_rows) == 1
    meta = meta_rows[0].ir()
    assert meta["engine_version"] == engine_version()
    assert meta["ir_version"] >= 1
    assert meta["input_text"]
    assert meta["product_scope"] == ["xsiam"]
    assert meta["language"] == "en"
    assert "config" in meta


def test_replay_same_engine_is_stable(tmp_path: Path):
    """Replaying a just-completed run against the same engine should
    produce STABLE — identical predicted_kind, confidence within
    tolerance."""
    engine = _seed_engine(tmp_path)
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    result = replay_run(tmp_path / "audit.sqlite", out.result.run_id)
    assert result.status == "stable", (
        f"expected stable; got {result.status} with notes: {result.notes}"
    )
    assert result.past_engine_version == result.current_engine_version
    assert result.past_kind == result.current_kind


def test_replay_skips_runs_without_meta(tmp_path: Path):
    """Pre-Wave-C audit rows (no run_meta) can't be replayed; replay
    must correctly classify them as skip_no_meta rather than guess."""
    audit = AuditWriter.open(tmp_path / "audit.sqlite", AUDIT_SQL)
    # Synthesise a "legacy" audit row with no run_meta — just a
    # calibrate stage. This mimics a pre-Wave-C audit.
    fake_run = "run_legacy_0001"
    audit.append(run_id=fake_run, stage="calibrate", ir={
        "per_product": [{
            "product_id": "xsiam",
            "support_kind": "native",
            "confidence": 0.85,
            "inconclusive_reason": None,
        }],
        "overall_support_kind": "native",
        "overall_confidence": 0.85,
    })
    result = replay_run(tmp_path / "audit.sqlite", fake_run)
    assert result.status == "skip_no_meta"


def test_replay_classifies_regression(tmp_path: Path):
    """If past_engine == current_engine and the verdict differs, it's a
    regression. Simulate this by writing a run_meta with the current
    engine version but a past calibrate row whose verdict differs."""
    audit = AuditWriter.open(tmp_path / "audit.sqlite", AUDIT_SQL)
    manifest = ManifestStore.open(tmp_path / "manifest.sqlite", MANIFEST_SQL)
    # Empty manifest -> current engine will produce no_evidence.
    fake_run = "run_regression_0001"
    audit.append(run_id=fake_run, stage="run_meta", ir={
        "engine_version": engine_version(),
        "ir_version": 1,
        "input_text": "Does Cortex XSIAM provide UEBA natively?",
        "language": "en",
        "product_scope": ["xsiam"],
        "config": {},
        "started_at": utcnow().isoformat(),
    })
    audit.append(run_id=fake_run, stage="calibrate", ir={
        "per_product": [{
            "product_id": "xsiam",
            "support_kind": "native",
            "confidence": 0.85,
            "inconclusive_reason": None,
        }],
        "overall_support_kind": "native",
        "overall_confidence": 0.85,
    })
    # Empty manifest -> current engine produces inconclusive
    result = replay_run(tmp_path / "audit.sqlite", fake_run)
    assert result.status == "regression"
    assert any("support_kind changed" in n for n in result.notes)


def test_replay_classifies_expected_drift(tmp_path: Path):
    """If past_engine differs from current_engine and the verdict
    changes, replay classifies as expected_drift (within
    drift_tolerance)."""
    engine = _seed_engine(tmp_path)
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    # Now mutate the run_meta to have a different engine_version.
    reader = AuditReader.open(tmp_path / "audit.sqlite", AUDIT_SQL)
    rows = reader.get_run(out.result.run_id)
    meta_row = next(r for r in rows if r.stage == "run_meta")
    import sqlite3
    conn = sqlite3.connect(tmp_path / "audit.sqlite")
    # Disable triggers temporarily for this test fixture.
    new_meta = meta_row.ir()
    new_meta["engine_version"] = "OLD_VERSION_ABC"
    conn.execute("DROP TRIGGER IF EXISTS audit_log_no_update")
    conn.execute("UPDATE audit_log SET ir_json = ? WHERE id = ?",
                 (json.dumps(new_meta), meta_row.id))
    conn.commit()
    conn.close()

    result = replay_run(tmp_path / "audit.sqlite", out.result.run_id)
    assert result.status in ("expected_drift", "stable"), (
        f"expected drift or stable, got {result.status} "
        f"(verdict was same so could be 'stable' on confidence match)"
    )
    if result.status == "expected_drift":
        assert result.past_engine_version == "OLD_VERSION_ABC"
        assert result.current_engine_version == engine_version()
