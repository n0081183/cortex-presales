"""Wave E item 1: requirement-level scope hint tests.

Verifies that the segmenter computes a `local_context_scope` for each
extracted requirement based on the surrounding section heading + the
last 3 paragraphs of context, and that `run_batch` uses it.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from docx import Document  # type: ignore[import-untyped]

from cortex_intake import (
    BatchStore, classify_requirement, extract_requirements,
    infer_product_scope, parse_docx,
)
from cortex_intake._ontology import detect_products
from cortex_intake.segment import _compute_local_scopes, _dominant_products


# ─── _dominant_products unit ──────────────────────────────────────


def test_dominant_returns_empty_for_weak_signal():
    """Single mention isn't enough — too easy to false-positive."""
    assert _dominant_products({"xsiam": 1}) == []


def test_dominant_returns_top_when_clear_winner():
    out = _dominant_products({"xsiam": 4, "xdr": 1})
    assert out == ["xsiam"]


def test_dominant_returns_codominant_when_tied():
    """When two products tie at the top, both win — the band is 2x."""
    out = _dominant_products({"xsiam": 2, "xdr": 2})
    assert set(out) == {"xsiam", "xdr"}


def test_dominant_excludes_runner_up_outside_band():
    """Runner-up at < top/2 is excluded."""
    out = _dominant_products({"xsiam": 4, "xdr": 1})
    assert "xdr" not in out


def test_dominant_is_deterministic():
    """Order matches ontology iteration order for stable output."""
    a = _dominant_products({"xdr": 3, "xsiam": 3})
    b = _dominant_products({"xsiam": 3, "xdr": 3})
    assert a == b


# ─── _compute_local_scopes integration ────────────────────────────


def test_section_heading_provides_scope_for_anonymous_requirement(
    tmp_path: Path,
):
    """A requirement that says 'the system shall…' under a section
    titled 'Cortex XSIAM Requirements' should pick up xsiam scope."""
    d = Document()
    d.add_heading("Cortex XSIAM Requirements", level=1)
    d.add_paragraph(
        "The system shall provide UEBA natively."
    )
    d.add_paragraph(
        "XSIAM must integrate with XSOAR."
    )
    p = tmp_path / "xsiam_section.docx"
    d.save(str(p))

    parsed = parse_docx(p)
    reqs = extract_requirements(parsed)
    # The 'the system shall' requirement has no product in its text,
    # but the local context (section heading 'Cortex XSIAM…') should
    # have surfaced xsiam.
    anon = next(r for r in reqs if "the system" in r.text.lower())
    assert "xsiam" in anon.local_context_scope, (
        f"expected xsiam in local_context_scope, got "
        f"{anon.local_context_scope}; section_path={anon.source.section_path}"
    )


def test_local_scope_empty_when_no_product_dominates(tmp_path: Path):
    """A requirement with no product context anywhere → empty scope."""
    d = Document()
    d.add_heading("General Requirements", level=1)
    d.add_paragraph("The supplier shall provide professional services.")
    d.add_paragraph("Training shall be available on request.")
    p = tmp_path / "no_product.docx"
    d.save(str(p))

    parsed = parse_docx(p)
    reqs = extract_requirements(parsed)
    for r in reqs:
        assert r.local_context_scope == [], (
            f"expected empty scope, got {r.local_context_scope}"
        )


def test_local_scope_uses_rolling_context_within_section(tmp_path: Path):
    """Three preceding paragraphs that mention a product → scope hit."""
    d = Document()
    d.add_heading("Requirements", level=1)
    d.add_paragraph("This RFP targets the Cortex XSIAM platform.")
    d.add_paragraph("Cortex XSIAM is the system under evaluation.")
    d.add_paragraph("XSIAM deployment is in-scope.")
    d.add_paragraph("The system shall provide UEBA natively.")
    p = tmp_path / "rolling.docx"
    d.save(str(p))

    parsed = parse_docx(p)
    reqs = extract_requirements(parsed)
    target = next(r for r in reqs if "UEBA natively" in r.text)
    assert "xsiam" in target.local_context_scope


def test_local_scope_resets_at_section_boundary(tmp_path: Path):
    """Crossing a section boundary should clear the rolling context.

    Without this, a 'Cortex XSIAM…' first section would leak scope
    into a later 'Vendor Information' section — the wrong behaviour
    for documents that mix RFP technical content with vendor profile
    sections.
    """
    d = Document()
    d.add_heading("Cortex XSIAM Requirements", level=1)
    d.add_paragraph("XSIAM shall do various things.")
    d.add_heading("Vendor Information", level=1)
    d.add_paragraph("The vendor shall provide references.")
    p = tmp_path / "section_reset.docx"
    d.save(str(p))

    parsed = parse_docx(p)
    reqs = extract_requirements(parsed)
    vendor = next(r for r in reqs if "references" in r.text)
    # The vendor-info section has no xsiam mentions of its own —
    # the scope hint should NOT carry over.
    assert "xsiam" not in vendor.local_context_scope, (
        f"section boundary leaked xsiam scope into vendor section: "
        f"{vendor.local_context_scope}"
    )


def test_local_scope_persists_through_batch_store(tmp_path: Path):
    """Round-trip: extract → persist → read back. The new column
    `local_context_scope_json` must survive the SQLite trip.

    Uses a custom fixture (rather than rfp_docx) so the section
    heading explicitly names a product; otherwise the scope hint
    correctly returns empty and the round-trip is degenerate.
    """
    d = Document()
    d.add_heading("Cortex XSIAM Requirements", level=1)
    d.add_paragraph("The system shall provide UEBA natively.")
    d.add_paragraph("Multi-tenant SOAR playbooks must be supported.")
    p = tmp_path / "scoped.docx"
    d.save(str(p))

    parsed = parse_docx(p)
    reqs = extract_requirements(parsed)
    has_any = any(r.local_context_scope for r in reqs)
    assert has_any, "fixture should yield ≥1 requirement with a scope hint"

    with BatchStore.open(tmp_path / "store.sqlite") as store:
        batch_id = store.create_batch(parsed, reqs)
        for r in store.list_requirements(batch_id):
            original = next(o for o in reqs
                            if o.requirement_id == r.requirement_id)
            assert r.local_context_scope == original.local_context_scope


def test_v1_store_migrates_cleanly(tmp_path: Path):
    """A SQLite file created with the v1 schema (no
    local_context_scope_json column) must open and migrate forward
    without losing data. We simulate by writing the column-less form
    by hand."""
    import sqlite3
    db = tmp_path / "old.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE schema_meta (
            id INTEGER PRIMARY KEY,
            schema_version INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        INSERT INTO schema_meta VALUES (1, 1, '2026-05-01T00:00:00Z');
        CREATE TABLE batches (
            batch_id TEXT PRIMARY KEY,
            document_id TEXT NOT NULL,
            source_filename TEXT NOT NULL,
            source_format TEXT NOT NULL,
            parsed_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            status TEXT NOT NULL,
            warnings_json TEXT NOT NULL DEFAULT '[]',
            page_count INTEGER,
            used_ocr INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE requirements (
            requirement_id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL,
            text TEXT NOT NULL,
            original_text TEXT NOT NULL,
            classification TEXT NOT NULL,
            original_classification TEXT NOT NULL,
            classification_confidence REAL NOT NULL,
            classification_reasons TEXT NOT NULL,
            source_json TEXT NOT NULL,
            parent_block_id TEXT NOT NULL,
            language TEXT NOT NULL,
            is_compound_split INTEGER NOT NULL DEFAULT 0,
            user_edited INTEGER NOT NULL DEFAULT 0,
            user_excluded INTEGER NOT NULL DEFAULT 0,
            position INTEGER NOT NULL
        );
    """)
    conn.commit()
    conn.close()
    # Opening through BatchStore must run the v1→v2 migration.
    with BatchStore.open(db) as store:
        # Schema introspection: column exists.
        cols = [
            row["name"] for row in
            store._conn.execute("PRAGMA table_info(requirements)").fetchall()
        ]
        assert "local_context_scope_json" in cols
        # schema_meta has been bumped.
        ver = store._conn.execute(
            "SELECT schema_version FROM schema_meta WHERE id = 1"
        ).fetchone()["schema_version"]
        assert ver == 2
