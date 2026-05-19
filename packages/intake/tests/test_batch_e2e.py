"""End-to-end batch test.

Wires up the real VerifyEngine against an in-memory corpus that
contains material supporting (or denying) the RFP requirements, then
drives the full batch lifecycle:

    parse_docx -> extract_requirements -> create_batch
        -> run_batch -> aggregate -> render_markdown_report

and asserts the round-trip produces sensible verdicts + a non-empty
report.
"""
from __future__ import annotations

from pathlib import Path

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

from cortex_intake.batch import aggregate, run_batch
from cortex_intake.docx_parser import parse_docx
from cortex_intake.export import render_markdown_report
from cortex_intake.persistence import BatchStore
from cortex_intake.segment import extract_requirements

REPO_ROOT = Path(__file__).resolve().parents[3]
ALIASES_YAML = REPO_ROOT / "corpus" / "aliases.yaml"
ONTOLOGY_YAML = REPO_ROOT / "corpus" / "ontology" / "cortex.yaml"
MANIFEST_SQL = REPO_ROOT / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
AUDIT_SQL = REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql"


def _build_engine(tmp_path: Path) -> VerifyEngine:
    """A small in-memory corpus that affirms UEBA + SOAR for XSIAM."""
    manifest = ManifestStore.open(tmp_path / "manifest.sqlite", MANIFEST_SQL)
    audit = AuditWriter.open(tmp_path / "audit.sqlite", AUDIT_SQL)
    manifest.upsert_document(DocumentRecord(
        publication_id="xsiam_overview",
        product_id="xsiam",
        title="XSIAM features",
        source_url="https://docs-cortex.paloaltonetworks.com/r/xsiam_overview",
        local_path="xsiam/xsiam_overview.html",
        state="indexed",
        last_synced_at=utcnow(),
    ))
    chunks = []
    for i, (pub, text) in enumerate([
        ("xsiam_overview",
         "Cortex XSIAM natively supports UEBA out of the box."),
        ("xsiam_overview",
         "Cortex XSIAM includes SOAR playbooks in the standard subscription bundle."),
    ]):
        chunks.append(Chunk(
            chunk_id=Chunk.compute_id(
                publication_id=pub, topic_id=f"t{i}",
                char_offset_start=i*1000, char_offset_end=i*1000+len(text),
                text=text,
            ),
            publication_id=pub, topic_id=f"t{i}", product_id="xsiam",
            source_url="https://docs-cortex.paloaltonetworks.com/r/xsiam_overview",
            language="en", text=text,
            char_offset_start=i*1000, char_offset_end=i*1000+len(text),
            content_sha256=Chunk.compute_content_sha(text),
            created_at=utcnow(), breadcrumb=["Cortex XSIAM"],
        ))
    manifest.upsert_chunks(chunks)
    idx = InMemoryIndex(); idx.index(chunks)
    return VerifyEngine(
        ontology=load_ontology(ONTOLOGY_YAML),
        aliases=load_aliases(ALIASES_YAML),
        dense=InMemoryDense(idx=idx),
        lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(),
        manifest=manifest, audit=audit,
        config=VerifyConfig(),
    )


def test_batch_e2e_extract_run_export(rfp_docx: Path, tmp_path: Path):
    # Step 1: parse + classify
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    technical = [r for r in reqs if r.classification == "technical"]
    assert technical, "should have some technical requirements"

    # Step 2: persist
    store = BatchStore.open(tmp_path / "store.sqlite")
    batch_id = store.create_batch(pd, reqs)
    assert store.get_batch(batch_id).status == "extracted"  # type: ignore[union-attr]

    # Step 3: run through VerifyEngine
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    engine = _build_engine(engine_dir)
    agg = run_batch(store, batch_id, engine)
    assert store.get_batch(batch_id).status == "verified"  # type: ignore[union-attr]
    assert agg.total == len(technical)
    # We seeded affirmative XSIAM UEBA + SOAR chunks, so at least some
    # verdicts should be non-inconclusive.
    decisive = sum(v for k, v in agg.by_kind.items() if k != "inconclusive")
    assert decisive >= 1, f"expected decisive verdicts, got {agg.by_kind}"

    # Step 4: render markdown
    md = render_markdown_report(store, batch_id)
    assert "# Batch report" in md
    assert "## Summary" in md
    assert "## Per-requirement verdicts" in md
    # The Markdown body should mention at least one of the requirements.
    assert any(r.text.split(".")[0][:30] in md for r in technical)


def test_batch_e2e_user_excluded_requirements_not_run(
    rfp_docx: Path, tmp_path: Path,
):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    store = BatchStore.open(tmp_path / "store.sqlite")
    batch_id = store.create_batch(pd, reqs)
    # Exclude every technical requirement.
    for r in store.list_requirements(batch_id, classification="technical"):
        store.set_excluded(r.requirement_id, True)
    engine_dir = tmp_path / "engine"; engine_dir.mkdir()
    engine = _build_engine(engine_dir)
    agg = run_batch(store, batch_id, engine)
    assert agg.total == 0


def test_batch_aggregation_counts_match_results(rfp_docx: Path, tmp_path: Path):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    store = BatchStore.open(tmp_path / "store.sqlite")
    batch_id = store.create_batch(pd, reqs)
    engine_dir = tmp_path / "engine"; engine_dir.mkdir()
    engine = _build_engine(engine_dir)
    agg = run_batch(store, batch_id, engine)
    results = store.list_verify_results(batch_id)
    assert agg.total == len(results)
    assert sum(agg.by_kind.values()) == agg.total
