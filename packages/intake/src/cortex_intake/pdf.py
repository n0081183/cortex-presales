"""PDF parsing for the BATCH mode.

Strategy
========

Two backends:
  1. **pypdf** (always available) — text extraction page by page,
     paragraph splitting on blank lines, heading detection via regex
     heuristics (numbered patterns like "1.2 Title", short uppercase
     lines).
  2. **pdfplumber** (optional, `pip install cortex-intake[tables]`) —
     used to extract STRUCTURED tables. When present, every page is
     scanned for tables before pypdf text extraction; tables are
     emitted as `Block(kind='table')` with a linked `Table` entry on
     ParsedDocument.tables. Page text passed to pypdf has the table
     regions still in it (pdfplumber doesn't mutate the PDF) — the
     dedup step removes paragraphs whose text is fully contained in
     an already-emitted table row.

The pypdf path always runs and produces a complete `ParsedDocument`;
pdfplumber, if available, augments it. If pdfplumber is absent, the
parser records a warning per page that contains a table-like
structure (detected via the pipe-row heuristic).

OCR fallback
============

When pypdf returns empty text for a page (typical for scanned PDFs),
the parser routes that page through the OCR pathway. The OCR backend
is pluggable (`cortex_intake.ocr.OCRBackend`); the default is a stub
that raises `OCRNotConfigured` with a clear message.

Source-location tracking
========================

Every block records its 1-indexed `page` and the 0-based
`paragraph_index` within that page. Char offsets are into the
paragraph text. Table blocks record the bounding region's top-left
(approximately) as char_start=0 since cells aren't textually
positioned in the source.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path

from pypdf import PdfReader

from cortex_intake.docx_parser import _build_sections  # share section logic
from cortex_intake.ir import (
    Block, BlockKind, ParsedDocument, SourceLocation, Table,
)
from cortex_intake.ocr import OCRBackend, OCRNotConfigured

# pdfplumber is optional — install via `pip install cortex-intake[tables]`.
try:
    import pdfplumber  # type: ignore[import-untyped]
    _HAS_PDFPLUMBER = True
except ImportError:
    _HAS_PDFPLUMBER = False


# ─── Heading heuristics ────────────────────────────────────────────


# Numbered headings: "1.", "1.1", "1.2.3", up to 5 levels.
_NUM_HEADING_RE = re.compile(r"^\s*(\d+(?:\.\d+){0,4})\.?\s+\S")
# All-uppercase short lines (<= 80 chars, no terminal '.'), or
# heading-cased short lines. Heuristic.
_UPPER_HEADING_RE = re.compile(r"^[A-Z][A-Z0-9 \-:&/(),]{2,80}$")


def _detect_heading(line: str) -> tuple[BlockKind, int] | None:
    """Return (kind, level) if the line looks like a heading."""
    s = line.strip()
    if not s:
        return None
    m = _NUM_HEADING_RE.match(s)
    if m:
        depth = m.group(1).count(".") + 1
        return ("heading", min(depth, 5))
    if len(s) <= 80 and _UPPER_HEADING_RE.match(s) and not s.endswith("."):
        return ("heading", 2)
    return None


# List bullets: "-", "*", "•", "—" (em dash), or "1)", "1.", "(a)".
_LIST_PREFIX_RE = re.compile(
    r"^\s*(?:[-*•—]|\(?[a-zA-Z0-9]{1,3}[\.\)])\s+\S"
)


def _detect_list_item(line: str) -> bool:
    return bool(_LIST_PREFIX_RE.match(line))


# ─── Paragraph splitting ───────────────────────────────────────────


def _split_paragraphs(page_text: str) -> list[str]:
    """Split page text into paragraphs.

    PDF text extraction often emits a newline per text run, not per
    paragraph. We treat ONE-OR-MORE blank lines as paragraph
    separators, and JOIN single-newline-separated lines into the same
    paragraph (with a space).
    """
    if not page_text.strip():
        return []
    # Normalise: replace single newlines with spaces, keep blank-line
    # gaps as paragraph breaks.
    out: list[str] = []
    buf: list[str] = []
    for raw in page_text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            if buf:
                out.append(" ".join(buf).strip())
                buf = []
            continue
        # Headings and list items are their own paragraphs — don't
        # merge them into surrounding prose. Flush the buffer first.
        head = _detect_heading(line)
        is_list = _detect_list_item(line)
        if head is not None or is_list:
            if buf:
                out.append(" ".join(buf).strip())
                buf = []
            out.append(line.strip())
            continue
        buf.append(line.strip())
    if buf:
        out.append(" ".join(buf).strip())
    return [p for p in out if p]


# ─── Main entry point ─────────────────────────────────────────────


def parse_pdf(
    path: Path, *, ocr: OCRBackend | None = None,
) -> ParsedDocument:
    """Parse a .pdf file into a ParsedDocument.

    Args:
      path: filesystem path to the PDF.
      ocr: optional OCR backend used when a page yields no text. If
           None, OCR is skipped (a warning is recorded for empty pages).
    """
    if not path.exists():
        raise FileNotFoundError(f"PDF not found: {path}")
    document_id = _document_id_from_path(path)
    warnings: list[str] = []
    used_ocr = False

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        # pypdf can decrypt empty-password PDFs transparently if we ask.
        try:
            reader.decrypt("")  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"PDF is encrypted; cannot read: {exc!r}")
            return _empty_doc(path, document_id, warnings)

    blocks: list[Block] = []
    tables: list[Table] = []
    page_count = len(reader.pages)
    global_para_idx = 0

    # Wave E item 2: pre-extract structured tables via pdfplumber when
    # available. We hold a per-page list of (block, table) pairs so we
    # can interleave them into the block stream alongside paragraphs
    # and skip paragraph text that's already captured in a table.
    page_tables: dict[int, list[tuple[Block, Table]]] = {}
    skip_phrases: set[str] = set()
    if _HAS_PDFPLUMBER:
        try:
            with pdfplumber.open(str(path)) as plumb:
                for page_i, plumb_page in enumerate(plumb.pages, start=1):
                    extracted = plumb_page.extract_tables() or []
                    for t_i, raw_cells in enumerate(extracted):
                        # pdfplumber returns list[list[str | None]]; normalise.
                        cells = [
                            [(c or "").strip() for c in row]
                            for row in raw_cells
                            if any(c and c.strip() for c in row)
                        ]
                        if not cells:
                            continue
                        flat_text = _render_table_as_text(cells)
                        block_id = _make_block_id(
                            document_id, page_i,
                            10_000 + t_i,  # reserve high para_idx for tables
                            flat_text,
                        )
                        b = Block(
                            block_id=block_id,
                            kind="table",
                            text=flat_text,
                            level=0,
                            style="Table",
                            location=SourceLocation(
                                page=page_i,
                                paragraph_index=10_000 + t_i,
                                char_start=0,
                                char_end=len(flat_text),
                                section_path=[],
                            ),
                        )
                        tab = Table(
                            block_id=block_id,
                            cells=cells,
                            header_row_count=_guess_header_rows(cells),
                        )
                        page_tables.setdefault(page_i, []).append((b, tab))
                        tables.append(tab)
                        # Phrases that the pypdf pass should skip:
                        # every individual cell, and the row-joined form
                        # (which is what pypdf usually emits for tables).
                        for row in cells:
                            for cell in row:
                                if cell and len(cell) >= 4:
                                    skip_phrases.add(cell)
                            joined = " ".join(c for c in row if c).strip()
                            if joined:
                                skip_phrases.add(joined)
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"pdfplumber table extraction failed: {exc!r}; "
                f"falling back to text-only path"
            )

    for page_i, page in enumerate(reader.pages, start=1):
        try:
            page_text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"page {page_i}: pypdf extract_text failed: {exc!r}")
            page_text = ""

        if not page_text.strip():
            # Try OCR if available.
            if ocr is not None:
                try:
                    page_text = ocr.extract_page_text(path, page_i)
                    if page_text.strip():
                        used_ocr = True
                except OCRNotConfigured as exc:
                    warnings.append(f"page {page_i}: OCR unavailable: {exc}")
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"page {page_i}: OCR failed: {exc!r}")
            if not page_text.strip():
                # Even an "empty" page may have produced tables via
                # pdfplumber's PDF-tree analysis — emit those.
                for b, _ in page_tables.get(page_i, []):
                    blocks.append(b)
                if not page_tables.get(page_i):
                    warnings.append(f"page {page_i}: no text extracted")
                continue

        for para_text in _split_paragraphs(page_text):
            if _is_redundant_with_table(para_text, skip_phrases):
                continue
            kind, level = _kind_and_level(para_text)
            block_id = _make_block_id(
                document_id, page_i, global_para_idx, para_text,
            )
            blocks.append(Block(
                block_id=block_id,
                kind=kind,
                text=para_text,
                level=level,
                style=None,
                location=SourceLocation(
                    page=page_i,
                    paragraph_index=global_para_idx,
                    char_start=0,
                    char_end=len(para_text),
                    section_path=[],
                ),
            ))
            global_para_idx += 1
        # Append any tables extracted from this page after its prose,
        # preserving document order.
        for b, _ in page_tables.get(page_i, []):
            blocks.append(b)

    # If pdfplumber isn't installed but the heuristic found pipe-rows,
    # surface a warning so users know there's a structural-extraction
    # opportunity being missed.
    if not _HAS_PDFPLUMBER and any(b.kind == "table_row" for b in blocks):
        warnings.append(
            "pdfplumber not installed; tables detected heuristically only — "
            "install via `pip install cortex-intake[tables]` for "
            "structured cell extraction"
        )

    sections = _build_sections(blocks)
    return ParsedDocument(
        document_id=document_id,
        source_filename=path.name,
        source_format="pdf",
        parsed_at=datetime.now(timezone.utc),
        blocks=blocks,
        sections=sections,
        page_count=page_count,
        used_ocr=used_ocr,
        warnings=warnings,
        tables=tables,
    )


# ─── Table helpers (Wave E item 2) ─────────────────────────────────


def _render_table_as_text(cells: list[list[str]]) -> str:
    """Render a 2D cell grid as a single text string.

    Format chosen for downstream readability (verify pipeline reads
    the block text) and for stable dedup against pypdf's emission:
    each row joined by " | ", rows separated by " · ". The exact
    format isn't load-bearing — what matters is that the same input
    produces the same output deterministically.
    """
    rows = [" | ".join(c for c in row if c) for row in cells]
    rows = [r for r in rows if r]
    return " · ".join(rows)


def _guess_header_rows(cells: list[list[str]]) -> int:
    """Heuristic: a header row has all non-empty cells AND none of
    them parse as numbers. One row only — most tables have a single
    header, occasionally two (group + sub-header)."""
    if not cells:
        return 0
    first = cells[0]
    if not first or not all(c.strip() for c in first):
        return 0
    # If any cell of the first row looks numeric, it's probably data.
    for c in first:
        try:
            float(c.replace(",", "").replace("%", "").strip())
            return 0
        except ValueError:
            pass
    return 1


def _is_redundant_with_table(para_text: str, skip_phrases: set[str]) -> bool:
    """True if `para_text` is fully composed of phrases already in a
    table cell. Conservative: rejects only when the entire paragraph
    is covered, to avoid dropping legitimate prose that happens to
    repeat a table-cell word."""
    if not para_text.strip() or not skip_phrases:
        return False
    stripped = para_text.strip()
    if stripped in skip_phrases:
        return True
    # Cell-by-cell coverage check: every word in para_text must come
    # from some skip_phrase. Cheap upper bound: if all skip_phrases
    # concatenated cover the text by substring, drop it.
    remaining = stripped
    # Sort longest-first so multi-word phrases match before single tokens.
    for phrase in sorted(skip_phrases, key=len, reverse=True):
        if phrase and phrase in remaining:
            remaining = remaining.replace(phrase, "", 1)
    return len(remaining.strip()) < 4


# ─── Helpers ───────────────────────────────────────────────────────


def _kind_and_level(text: str) -> tuple[BlockKind, int]:
    head = _detect_heading(text)
    if head is not None:
        return head
    if _detect_list_item(text):
        return ("list_item", 0)
    # Heuristic: rows that look like a pipe/tab-separated table.
    if "|" in text and text.count("|") >= 2 and len(text) < 400:
        return ("table_row", 0)
    return ("paragraph", 0)


def _empty_doc(
    path: Path, document_id: str, warnings: list[str],
) -> ParsedDocument:
    return ParsedDocument(
        document_id=document_id,
        source_filename=path.name,
        source_format="pdf",
        parsed_at=datetime.now(timezone.utc),
        blocks=[], sections=[],
        page_count=0, used_ocr=False,
        warnings=warnings,
    )


def _document_id_from_path(path: Path) -> str:
    content = path.read_bytes()
    return "doc_" + hashlib.sha256(content).hexdigest()[:16]


def _make_block_id(
    document_id: str, page: int, para_idx: int, text: str,
) -> str:
    h = hashlib.sha256()
    h.update(document_id.encode())
    h.update(f"p{page}_idx{para_idx}".encode())
    h.update(text.encode())
    return "blk_" + h.hexdigest()[:16]


__all__ = ["parse_pdf"]
