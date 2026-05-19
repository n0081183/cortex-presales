"""DOCX parser tests."""
from __future__ import annotations

from pathlib import Path

from cortex_intake.docx_parser import parse_docx
from cortex_intake.ir import ParsedDocument


def test_parse_docx_returns_parsed_document(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    assert isinstance(pd, ParsedDocument)
    assert pd.source_format == "docx"
    assert pd.page_count is None  # DOCX has no intrinsic pages
    assert pd.source_filename == "rfp.docx"
    assert len(pd.blocks) > 0
    assert pd.used_ocr is False


def test_parse_docx_identifies_heading_levels(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    headings = [b for b in pd.blocks if b.kind == "heading"]
    levels = {b.text: b.level for b in headings}
    assert levels["1. Technical Requirements"] == 1
    assert levels["1.1 SIEM Capabilities"] == 2
    assert levels["2. Commercial"] == 1


def test_parse_docx_extracts_list_items(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    lists = [b for b in pd.blocks if b.kind == "list_item"]
    texts = {b.text for b in lists}
    assert {"Windows 10 22H2", "Windows 11", "macOS 14"}.issubset(texts)


def test_parse_docx_flattens_tables_to_rows(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    tables = [b for b in pd.blocks if b.kind == "table_row"]
    # Header + data row.
    assert len(tables) == 2
    assert any("Feature" in b.text and "Tier" in b.text for b in tables)
    assert any("UEBA" in b.text and "Standard" in b.text for b in tables)


def test_parse_docx_preserves_section_path(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    # UEBA paragraph lives under "1. Technical Requirements" >
    # "1.1 SIEM Capabilities".
    ueba_block = next(
        b for b in pd.blocks if "UEBA natively" in b.text and b.kind == "paragraph"
    )
    assert ueba_block.location.section_path == [
        "1. Technical Requirements", "1.1 SIEM Capabilities",
    ]


def test_parse_docx_builds_hierarchical_sections(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    titles = [s.title for s in pd.sections]
    # Two top-level sections.
    assert "1. Technical Requirements" in titles
    assert "2. Commercial" in titles
    tech = next(s for s in pd.sections if s.title == "1. Technical Requirements")
    child_titles = [c.title for c in tech.children]
    assert "1.1 SIEM Capabilities" in child_titles
    assert "1.2 Endpoint" in child_titles


def test_parse_docx_handles_empty_document(empty_docx: Path):
    pd = parse_docx(empty_docx)
    assert pd.blocks == []
    assert pd.sections == []


def test_parse_docx_paragraph_indices_monotonic(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    indices = [b.location.paragraph_index for b in pd.blocks]
    # Monotonic non-decreasing (tables can share base index).
    for a, b in zip(indices, indices[1:]):
        assert a <= b


def test_parse_docx_block_ids_are_stable(rfp_docx: Path):
    """Re-parsing the same file produces the same block IDs."""
    pd1 = parse_docx(rfp_docx)
    pd2 = parse_docx(rfp_docx)
    assert [b.block_id for b in pd1.blocks] == [b.block_id for b in pd2.blocks]


def test_parse_docx_missing_file_raises(tmp_path: Path):
    import pytest
    with pytest.raises(FileNotFoundError):
        parse_docx(tmp_path / "does_not_exist.docx")
