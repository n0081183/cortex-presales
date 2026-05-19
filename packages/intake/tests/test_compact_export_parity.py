"""Wave P · CLI ↔ web parity for the compact batch export.

The web API's ``/api/batch/{id}/export`` endpoint and the CLI's
``cortex-intake export --format compact`` must produce byte-identical
output. Wave P refactored both code paths to call the same renderer
(:func:`cortex_intake.export._render_compact`); this test pins that
contract.

Approach
========
1. Build a small in-memory batch with deterministic requirements +
   verify results.
2. Call ``render_batch_markdown_compact`` (the public function the
   CLI uses).
3. Call ``_render_compact`` directly with the same store-loaded data
   (the path the web API takes).
4. Both outputs must match modulo the trailing "Generated:" timestamp.

A separate test pins the CLI path end-to-end: invoke ``cortex-intake
export --format compact`` and re-verify byte parity vs the public
function.
"""
from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

import cortex_intake as ci
from cortex_intake.export import (
    _render_compact, render_batch_markdown_compact,
)


def _strip_ts(md: str) -> str:
    """Mask the 'Generated:' line so timestamps don't break the diff."""
    return re.sub(
        r"^- Generated: `[^`]+`$",
        "- Generated: `<TS>`",
        md, flags=re.MULTILINE,
    )


def _build_minimal_batch(tmp_path: Path) -> tuple[Path, str]:
    """Spin up a tiny store with one requirement + one verify result."""
    from cortex_intake.ir import (
        Block, ExtractedRequirement, ParsedDocument, SourceLocation,
    )
    from cortex_intake.persistence import BatchVerifyResult, BatchStore

    loc = SourceLocation(
        page=1, paragraph_index=0, char_start=0, char_end=42,
        section_path=["Section 1"],
    )
    block = Block(
        block_id="blk_test_0001", kind="paragraph",
        text="The platform must support UEBA natively.",
        location=loc,
    )
    parsed = ParsedDocument(
        document_id="doc_compact_test",
        source_filename="parity-fixture.docx",
        source_format="docx",
        parsed_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
        blocks=[block], sections=[], page_count=1,
        used_ocr=False, warnings=[],
    )
    req = ExtractedRequirement(
        requirement_id="req_compact_test_aa01",
        document_id="doc_compact_test",
        text="The platform must support UEBA natively.",
        classification="technical",
        classification_confidence=0.95,
        classification_reasons=["test"],
        source=loc,
        parent_block_id="blk_test_0001",
        language="en",
        local_context_scope=["xsiam"],
    )
    store_path = tmp_path / "parity-store.sqlite"
    with BatchStore.open(store_path) as store:
        batch_id = store.create_batch(parsed, [req])
        store.save_verify_result(BatchVerifyResult(
            batch_id=batch_id,
            requirement_id=req.requirement_id,
            run_id="run_parity_test_aabb",
            support_kind="native",
            confidence=0.92,
            inconclusive_reason=None,
            requires_dc_review=False,
            answer_text="Cortex XSIAM provides UEBA out of the box.",
            markdown="# Answer\n\nCortex XSIAM provides UEBA out of the box.",
            citations=[{
                "publication_id": "xsiam-overview",
                "source_url": "https://docs.example/xsiam",
                "excerpt": "UEBA is provided natively.",
                "topic_id": "ueba",
            }],
            completed_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
        ))
    return store_path, batch_id


def test_compact_public_and_inner_match(tmp_path: Path):
    """``render_batch_markdown_compact`` and ``_render_compact``
    produce identical bytes when given the same store + batch."""
    store_path, batch_id = _build_minimal_batch(tmp_path)
    with ci.BatchStore.open(store_path) as store:
        via_public = render_batch_markdown_compact(store, batch_id)
        batch = store.get_batch(batch_id)
        requirements = store.list_requirements(
            batch_id, classification="technical", include_excluded=False,
        )
        results = store.list_verify_results(batch_id)
        via_inner = _render_compact(batch, requirements, results)
    assert _strip_ts(via_public) == _strip_ts(via_inner)


def test_compact_cli_matches_public_renderer(tmp_path: Path):
    """End-to-end CLI invocation matches the public renderer.

    ``cortex-intake export --format compact <id> out.md`` writes a
    file. We read it back and assert byte parity with the in-process
    renderer (modulo timestamps).
    """
    store_path, batch_id = _build_minimal_batch(tmp_path)
    # Render in-process FIRST, while the batch is still status='extracted'.
    # The CLI invocation below calls mark_exported as a side effect, so
    # if we rendered after the CLI, the in-process status would diverge.
    with ci.BatchStore.open(store_path) as store:
        public_output = render_batch_markdown_compact(store, batch_id)

    out_md = tmp_path / "out.md"
    proc = subprocess.run(
        [
            sys.executable, "-m", "cortex_intake.cli",
            "--store", str(store_path),
            "export", "--format", "compact",
            batch_id, str(out_md),
        ],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert out_md.exists()
    cli_output = out_md.read_text(encoding="utf-8")

    assert _strip_ts(cli_output) == _strip_ts(public_output)


def test_compact_format_layout_invariants(tmp_path: Path):
    """Lock the compact layout: numbered ``## N. <text>`` sections,
    no summary table, ``Generated:`` line in the metadata block.

    Distinct from the full-report layout (no ``## Summary`` section,
    no breadcrumb headings).
    """
    store_path, batch_id = _build_minimal_batch(tmp_path)
    with ci.BatchStore.open(store_path) as store:
        compact = render_batch_markdown_compact(store, batch_id)
    assert "# Cortex Presales — Batch report" in compact
    assert "- Generated:" in compact
    # Numbered section header, NOT a section-breadcrumb header.
    assert "## 1. The platform must support UEBA natively." in compact
    # No summary table.
    assert "## Summary" not in compact
    assert "| support_kind | count |" not in compact
    # Evidence appears as inline bullets, not a Citations: prefix.
    assert "**Evidence**" in compact
    assert "Citations:" not in compact
