"""Wave E item 2: structured PDF table extraction via pdfplumber."""
from __future__ import annotations

from pathlib import Path

import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from cortex_intake import parse_pdf


# Skip when pdfplumber isn't installed — the optional [tables] extra.
pdfplumber = pytest.importorskip("pdfplumber")


@pytest.fixture()
def capability_matrix_pdf(tmp_path: Path) -> Path:
    """A PDF with one explicit capability/tier matrix, bordered so
    pdfplumber's default detection mode can pick it up."""
    p = tmp_path / "capability_matrix.pdf"
    doc = SimpleDocTemplate(str(p), pagesize=letter)
    styles = getSampleStyleSheet()
    t = Table([
        ["Capability", "XSIAM", "XDR"],
        ["UEBA", "Native", "Add-on"],
        ["SOAR playbooks", "Bundle", "Integration"],
        ["EDR", "Native", "Native"],
    ])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ]))
    doc.build([
        Paragraph("1. Technical Requirements", styles["Heading1"]),
        Spacer(1, 12),
        Paragraph("Capability/tier matrix:", styles["BodyText"]),
        Spacer(1, 12),
        t,
    ])
    return p


def test_pdfplumber_extracts_structured_table(capability_matrix_pdf: Path):
    parsed = parse_pdf(capability_matrix_pdf)
    assert len(parsed.tables) == 1
    tab = parsed.tables[0]
    # 4 rows × 3 cols.
    assert len(tab.cells) == 4
    assert all(len(row) == 3 for row in tab.cells)
    # Content preserved cell-by-cell.
    assert tab.cells[0] == ["Capability", "XSIAM", "XDR"]
    assert tab.cells[1] == ["UEBA", "Native", "Add-on"]
    assert tab.cells[2] == ["SOAR playbooks", "Bundle", "Integration"]
    assert tab.cells[3] == ["EDR", "Native", "Native"]
    # Header detected.
    assert tab.header_row_count == 1


def test_pdfplumber_table_block_linked_to_table_entry(
    capability_matrix_pdf: Path,
):
    """The table Block's block_id is the join key to the Table model."""
    parsed = parse_pdf(capability_matrix_pdf)
    table_blocks = [b for b in parsed.blocks if b.kind == "table"]
    assert len(table_blocks) == 1
    assert table_blocks[0].block_id == parsed.tables[0].block_id


def test_pdfplumber_table_block_text_is_human_readable(
    capability_matrix_pdf: Path,
):
    """The Block.text rendering must be human-readable and contain
    every cell value — verify pipeline and search both read this."""
    parsed = parse_pdf(capability_matrix_pdf)
    block = next(b for b in parsed.blocks if b.kind == "table")
    for cell_value in ["UEBA", "SOAR playbooks", "EDR",
                       "Native", "Bundle", "Integration", "Add-on"]:
        assert cell_value in block.text, (
            f"cell {cell_value!r} missing from rendered text: {block.text!r}"
        )


def test_pdfplumber_table_source_location_records_page(
    capability_matrix_pdf: Path,
):
    parsed = parse_pdf(capability_matrix_pdf)
    block = next(b for b in parsed.blocks if b.kind == "table")
    assert block.location.page == 1


def test_pdfplumber_handles_pdf_without_tables(tmp_path: Path):
    """A PDF with no tables shouldn't yield a Table entry."""
    p = tmp_path / "no_tables.pdf"
    doc = SimpleDocTemplate(str(p), pagesize=letter)
    styles = getSampleStyleSheet()
    doc.build([
        Paragraph("Just paragraphs here.", styles["BodyText"]),
        Paragraph("No tables to extract.", styles["BodyText"]),
    ])
    parsed = parse_pdf(p)
    assert parsed.tables == []
    assert not any(b.kind == "table" for b in parsed.blocks)


def test_pdfplumber_header_detection_skips_numeric_first_row(tmp_path: Path):
    """If the first row is all numeric, it's data, not a header."""
    p = tmp_path / "numeric_first_row.pdf"
    doc = SimpleDocTemplate(str(p), pagesize=letter)
    t = Table([
        ["100", "200", "300"],
        ["a", "b", "c"],
    ])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
    ]))
    doc.build([t])
    parsed = parse_pdf(p)
    if parsed.tables:
        assert parsed.tables[0].header_row_count == 0
