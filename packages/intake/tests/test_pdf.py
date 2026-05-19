"""PDF parser tests."""
from __future__ import annotations

from pathlib import Path

import pytest

from cortex_intake.ir import ParsedDocument
from cortex_intake.ocr import OCRNotConfigured, _DefaultOCRStub
from cortex_intake.pdf import parse_pdf


def test_parse_pdf_returns_parsed_document(rfp_pdf: Path):
    pd = parse_pdf(rfp_pdf)
    assert isinstance(pd, ParsedDocument)
    assert pd.source_format == "pdf"
    assert pd.page_count is not None
    assert pd.page_count >= 1


def test_parse_pdf_detects_numbered_headings(rfp_pdf: Path):
    pd = parse_pdf(rfp_pdf)
    headings = [b for b in pd.blocks if b.kind == "heading"]
    titles = {b.text for b in headings}
    assert any("1. Technical Requirements" in t for t in titles)
    assert any("2. Commercial" in t for t in titles)


def test_parse_pdf_records_page_numbers(rfp_pdf: Path):
    pd = parse_pdf(rfp_pdf)
    for b in pd.blocks:
        assert b.location.page is not None
        assert b.location.page >= 1


def test_parse_pdf_handles_empty_pages(empty_pdf: Path):
    pd = parse_pdf(empty_pdf)
    # Empty page yields no blocks but does record a warning.
    assert pd.blocks == []
    assert any("no text extracted" in w for w in pd.warnings)


def test_parse_pdf_detects_list_items(rfp_pdf: Path):
    pd = parse_pdf(rfp_pdf)
    lists = [b for b in pd.blocks if b.kind == "list_item"]
    assert any("Windows 10" in b.text for b in lists)


def test_parse_pdf_ocr_stub_records_warning(empty_pdf: Path):
    """If we hand the parser the default OCR stub, empty pages route
    through it and the stub raises OCRNotConfigured — the parser
    catches it and records a warning."""
    pd = parse_pdf(empty_pdf, ocr=_DefaultOCRStub())
    assert any("OCR unavailable" in w for w in pd.warnings)
    assert pd.used_ocr is False


def test_parse_pdf_ocr_backend_used_when_no_text(tmp_path: Path):
    """A custom OCR backend that returns text should fill the page
    and mark used_ocr=True."""
    class FakeOCR:
        def extract_page_text(self, path: Path, page: int) -> str:  # noqa: ARG002
            return "1. Technical Requirements\n\nUEBA shall be provided natively."

    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    p = tmp_path / "scanned.pdf"
    c = canvas.Canvas(str(p), pagesize=letter)
    c.showPage(); c.save()
    pd = parse_pdf(p, ocr=FakeOCR())
    assert pd.used_ocr is True
    assert any("UEBA" in b.text for b in pd.blocks)


def test_parse_pdf_block_ids_stable(rfp_pdf: Path):
    pd1 = parse_pdf(rfp_pdf)
    pd2 = parse_pdf(rfp_pdf)
    assert [b.block_id for b in pd1.blocks] == [b.block_id for b in pd2.blocks]


def test_parse_pdf_missing_file_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        parse_pdf(tmp_path / "does_not_exist.pdf")
