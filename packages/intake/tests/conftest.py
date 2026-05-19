"""Test fixtures for the intake package.

Fixtures generate small DOCX and PDF files on disk so the tests don't
depend on bundled binary fixtures. Both real libraries are exercised:
python-docx writes the DOCX, reportlab writes the PDF, and the
respective parsers read them back.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


# ─── DOCX fixtures ────────────────────────────────────────────────


@pytest.fixture()
def rfp_docx(tmp_path: Path) -> Path:
    """A small RFP-style DOCX with headings, paragraphs, a list, a
    table, and a mix of technical/commercial language."""
    p = tmp_path / "rfp.docx"
    d = Document()

    d.add_heading("1. Technical Requirements", level=1)

    d.add_heading("1.1 SIEM Capabilities", level=2)
    d.add_paragraph("The system shall provide UEBA natively.")
    d.add_paragraph(
        "Cortex XSIAM must include SOAR playbooks in the standard bundle."
    )

    d.add_heading("1.2 Endpoint", level=2)
    d.add_paragraph("Supported endpoints:")
    d.add_paragraph("Windows 10 22H2", style="List Bullet")
    d.add_paragraph("Windows 11", style="List Bullet")
    d.add_paragraph("macOS 14", style="List Bullet")

    table = d.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "Feature"
    table.rows[0].cells[1].text = "Tier"
    table.rows[1].cells[0].text = "UEBA"
    table.rows[1].cells[1].text = "Standard"

    d.add_heading("2. Commercial", level=1)
    d.add_paragraph(
        "Supplier shall provide 24/7 phone support and warranty for 3 years."
    )
    d.add_paragraph("Invoicing shall be monthly.")
    d.add_paragraph("Page 1 of 5")

    d.save(p)
    return p


@pytest.fixture()
def empty_docx(tmp_path: Path) -> Path:
    """A DOCX with zero blocks of body content. Edge case for the
    parser — it should produce an empty ParsedDocument, not crash."""
    p = tmp_path / "empty.docx"
    Document().save(p)
    return p


@pytest.fixture()
def compound_docx(tmp_path: Path) -> Path:
    """DOCX with compound sentences for the splitter."""
    p = tmp_path / "compound.docx"
    d = Document()
    d.add_heading("Requirements", level=1)
    d.add_paragraph(
        "The system shall support UEBA and include SOAR playbooks."
    )
    d.add_paragraph(
        "The platform supports Windows 10; supports Windows 11; supports macOS."
    )
    d.save(p)
    return p


# ─── PDF fixtures ─────────────────────────────────────────────────


def _write_pdf(path: Path, lines: list[str]) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    y = 750
    for line in lines:
        c.drawString(72, y, line)
        y -= 16
        if y < 72:
            c.showPage()
            y = 750
    c.save()


@pytest.fixture()
def rfp_pdf(tmp_path: Path) -> Path:
    """PDF analogue of rfp_docx."""
    p = tmp_path / "rfp.pdf"
    _write_pdf(p, [
        "1. Technical Requirements",
        "",
        "1.1 SIEM Capabilities",
        "",
        "The system shall provide UEBA natively.",
        "Cortex XSIAM must include SOAR playbooks in the standard bundle.",
        "",
        "1.2 Endpoint",
        "",
        "Supported endpoints:",
        "- Windows 10 22H2",
        "- Windows 11",
        "- macOS 14",
        "",
        "2. Commercial",
        "",
        "Supplier shall provide 24/7 phone support.",
        "Invoicing shall be monthly.",
        "Page 1 of 5",
    ])
    return p


@pytest.fixture()
def empty_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "empty.pdf"
    c = canvas.Canvas(str(p), pagesize=letter)
    c.showPage()
    c.save()
    return p
