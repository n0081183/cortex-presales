"""Wave E item: sample-report byte-determinism.

The Markdown report is a snapshot of a batch's state. Re-rendering the
same batch should produce the same bytes — modulo the wall-clock
timestamp on the trailing 'Generated at' line.

This test renders twice from the same store, strips the timestamp
line, and byte-compares. Any divergence indicates non-determinism in
extraction, classification, verify, or rendering — all bugs.

This is a determinism test, NOT a content-stability test. We don't
check that the output matches a checked-in snapshot, only that two
renders of the same state are identical. A Wave E item that
deliberately changes report content (e.g. items 1 and 5) doesn't
break this test — only intra-run divergence does.
"""
from __future__ import annotations

import re
from pathlib import Path

import cortex_intake as ci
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

REPO_ROOT = Path(__file__).resolve().parents[3]


def _strip_timestamps(md: str) -> str:
    """Strip the wall-clock 'Generated at ...' trailer; everything else
    must match byte-for-byte."""
    return re.sub(
        r"^_Generated at [^_]+_$", "_Generated at <TS>_",
        md, flags=re.MULTILINE,
    )


def test_render_markdown_report_is_deterministic(rfp_docx: Path, tmp_path: Path):
    """Render twice from the same batch state. Bytes must match
    (modulo timestamp trailer)."""
    parsed = ci.parse_docx(rfp_docx)
    reqs = ci.extract_requirements(parsed)
    with ci.BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(parsed, reqs)
        first = ci.render_markdown_report(store, batch_id)
        second = ci.render_markdown_report(store, batch_id)
    assert _strip_timestamps(first) == _strip_timestamps(second)


def test_extraction_is_deterministic(rfp_docx: Path):
    """Re-parsing the same file yields the same requirement IDs in
    the same order. Content-addressed IDs depend on (document_id +
    block location + text); any non-determinism in source-locations
    or text would surface as ID drift."""
    parsed_a = ci.parse_docx(rfp_docx)
    parsed_b = ci.parse_docx(rfp_docx)
    reqs_a = ci.extract_requirements(parsed_a)
    reqs_b = ci.extract_requirements(parsed_b)
    assert len(reqs_a) == len(reqs_b)
    for a, b in zip(reqs_a, reqs_b):
        assert a.requirement_id == b.requirement_id
        assert a.text == b.text
        assert a.classification == b.classification
        assert a.local_context_scope == b.local_context_scope


def test_full_batch_render_is_deterministic(rfp_docx: Path, tmp_path: Path):
    """End-to-end determinism: parse, extract, persist, render. Two
    independent runs from the same fixture file produce the same
    Markdown (modulo timestamps)."""
    def run(label: str) -> str:
        with ci.BatchStore.open(tmp_path / f"store_{label}.sqlite") as store:
            parsed = ci.parse_docx(rfp_docx)
            reqs = ci.extract_requirements(parsed)
            bid = store.create_batch(parsed, reqs)
            return ci.render_markdown_report(store, bid)

    a = _strip_timestamps(run("a"))
    b = _strip_timestamps(run("b"))

    # The only legitimate divergence between runs is the batch_id
    # (uuid4-generated), which appears in the header. Strip it.
    a = re.sub(r"`batch_[a-f0-9]+`", "`batch_<UUID>`", a)
    b = re.sub(r"`batch_[a-f0-9]+`", "`batch_<UUID>`", b)
    # Same for created_at timestamp on the batch summary line.
    a = re.sub(r"Parsed at: \S+", "Parsed at: <TS>", a)
    b = re.sub(r"Parsed at: \S+", "Parsed at: <TS>", b)
    assert a == b
