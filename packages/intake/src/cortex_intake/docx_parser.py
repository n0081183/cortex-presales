"""DOCX parsing for the BATCH mode.

Strategy
========

python-docx exposes the document as a flat sequence of paragraphs and
tables. Each paragraph carries its style name (e.g. "Heading 1",
"List Bullet", "Normal"). We:

1. Iterate body elements in document order (paragraphs *and* tables —
   python-docx's `iter_inner_content` keeps order).
2. Map each paragraph's style to a BlockKind (heading / paragraph /
   list_item) using both the style name and the numPr / pStyle XML
   when the style name is unhelpful (numbered lists often appear as
   style="Normal" with numbering applied separately).
3. Flatten tables to one Block per row, separator " | ".
4. Build the hierarchical Section tree from the heading sequence.

Source-location tracking
========================

DOCX has no intrinsic page numbers (they're a render-time concept).
We track `paragraph_index` instead — the 0-based position in the
document body — which is stable across edits and what the user can
search for in Word.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document  # type: ignore[import-untyped]
from docx.document import Document as _DocxDocument  # type: ignore[import-untyped]
from docx.oxml.ns import qn  # type: ignore[import-untyped]
from docx.table import Table  # type: ignore[import-untyped]
from docx.text.paragraph import Paragraph  # type: ignore[import-untyped]

from cortex_intake.ir import (
    Block, BlockKind, ParsedDocument, Section, SourceLocation,
)


def parse_docx(path: Path) -> ParsedDocument:
    """Parse a .docx file into a ParsedDocument.

    Raises FileNotFoundError if the file doesn't exist, and propagates
    docx-library errors (corrupt file, unsupported format) unchanged.
    """
    if not path.exists():
        raise FileNotFoundError(f"DOCX not found: {path}")
    doc: _DocxDocument = Document(str(path))
    document_id = _document_id_from_path(path)

    blocks: list[Block] = []
    warnings: list[str] = []

    # Walk the body in document order. `iter_inner_content` interleaves
    # paragraphs and tables correctly; without it, all tables would
    # appear at the end of the block list.
    for para_idx, element in enumerate(doc.iter_inner_content()):
        if isinstance(element, Paragraph):
            block = _paragraph_to_block(
                element, document_id, para_idx,
            )
            if block is not None:
                blocks.append(block)
        elif isinstance(element, Table):
            blocks.extend(_table_to_blocks(
                element, document_id, para_idx,
            ))
        else:  # pragma: no cover (defensive)
            warnings.append(f"skipped unexpected element at idx {para_idx}: "
                            f"{type(element).__name__}")

    sections = _build_sections(blocks)
    return ParsedDocument(
        document_id=document_id,
        source_filename=path.name,
        source_format="docx",
        parsed_at=datetime.now(timezone.utc),
        blocks=blocks,
        sections=sections,
        page_count=None,
        used_ocr=False,
        warnings=warnings,
    )


# ─── Paragraph -> Block ────────────────────────────────────────────


def _paragraph_to_block(
    para: Paragraph, document_id: str, para_idx: int,
) -> Block | None:
    text = para.text.strip()
    if not text:
        return None
    style_name = (para.style.name if para.style is not None else "") or ""
    kind, level = _classify_paragraph(para, style_name)
    block_id = _make_block_id(document_id, para_idx, text)
    return Block(
        block_id=block_id,
        kind=kind,
        text=text,
        level=level,
        style=style_name or None,
        location=SourceLocation(
            page=None,
            paragraph_index=para_idx,
            char_start=0,
            char_end=len(text),
            section_path=[],  # backfilled in _build_sections
        ),
    )


def _classify_paragraph(para: Paragraph, style_name: str) -> tuple[BlockKind, int]:
    """Map a DOCX paragraph to (kind, level).

    Decision order:
      1. Style name explicitly says "Heading N" -> heading at level N.
      2. Style name contains "List" or numbering XML present -> list_item.
      3. Default -> paragraph.
    """
    style_low = style_name.lower()
    if style_low.startswith("heading"):
        # "Heading 1", "Heading 2", ... — extract the number.
        parts = style_name.split()
        if len(parts) >= 2 and parts[1].isdigit():
            return "heading", min(int(parts[1]), 10)
        return "heading", 1
    if "title" in style_low:
        return "heading", 1
    if "subtitle" in style_low:
        return "heading", 2
    # Numbering: pStyle "List Paragraph" usually means a bullet/number
    # list, AND a numPr element confirms it.
    if "list" in style_low or _has_numbering(para):
        level = _numbering_level(para) or 0
        return "list_item", level
    return "paragraph", 0


def _has_numbering(para: Paragraph) -> bool:
    """True if the paragraph has a w:numPr element (= it's part of a
    numbered or bulleted list)."""
    pPr = para._p.find(qn("w:pPr"))
    if pPr is None:
        return False
    return pPr.find(qn("w:numPr")) is not None


def _numbering_level(para: Paragraph) -> int | None:
    """Return the w:ilvl value if present."""
    pPr = para._p.find(qn("w:pPr"))
    if pPr is None:
        return None
    numPr = pPr.find(qn("w:numPr"))
    if numPr is None:
        return None
    ilvl = numPr.find(qn("w:ilvl"))
    if ilvl is None:
        return None
    val = ilvl.get(qn("w:val"))
    try:
        return int(val) if val is not None else None
    except (TypeError, ValueError):
        return None


# ─── Tables -> Blocks ──────────────────────────────────────────────


def _table_to_blocks(
    table: Table, document_id: str, para_idx_base: int,
) -> list[Block]:
    """Flatten a table to one Block per row. Each row's text is the
    cell texts joined by ' | '."""
    out: list[Block] = []
    for row_i, row in enumerate(table.rows):
        cell_texts = [
            " ".join(p.text for p in cell.paragraphs).strip()
            for cell in row.cells
        ]
        row_text = " | ".join(t for t in cell_texts if t)
        if not row_text:
            continue
        para_idx = para_idx_base + row_i  # fractional ordering is fine
        block_id = _make_block_id(document_id, para_idx, row_text, salt=f"row{row_i}")
        out.append(Block(
            block_id=block_id,
            kind="table_row",
            text=row_text,
            level=0,
            style="Table",
            location=SourceLocation(
                page=None,
                paragraph_index=para_idx,
                char_start=0,
                char_end=len(row_text),
                section_path=[],
            ),
        ))
    return out


# ─── Section building (shared with PDF) ────────────────────────────


def _build_sections(blocks: list[Block]) -> list[Section]:
    """Build the hierarchical Section tree from heading blocks.

    Each heading block starts a new section at its level. The section
    contains the blocks that follow until the next heading at the
    same or shallower level. The first level-1 heading is the root of
    a top-level section; if the document starts with body content
    before any heading, that content goes into an implicit "Document"
    section at level 0.
    """
    if not blocks:
        return []

    top_sections: list[Section] = []
    # Stack of (section, level), where the top of stack is the most
    # recently opened section.
    stack: list[tuple[Section, int]] = []

    implicit_root: Section | None = None

    for b in blocks:
        if b.kind == "heading":
            new_section = Section(
                section_id=b.block_id,
                title=b.text,
                level=b.level,
                blocks=[],
                children=[],
                location=b.location,
            )
            # Pop until we find a parent at a strictly shallower level.
            while stack and stack[-1][1] >= b.level:
                stack.pop()
            if stack:
                parent_section = stack[-1][0]
                parent_section.children.append(new_section)
            else:
                top_sections.append(new_section)
            stack.append((new_section, b.level))
        else:
            target: Section
            if stack:
                target = stack[-1][0]
            else:
                if implicit_root is None:
                    implicit_root = Section(
                        section_id=f"{b.block_id}_root",
                        title="(unsectioned content)",
                        level=0, blocks=[], children=[],
                        location=b.location,
                    )
                    top_sections.insert(0, implicit_root)
                target = implicit_root
            target.blocks.append(b)

    # Backfill section_path on each block.
    _annotate_section_paths(top_sections, [])
    return top_sections


def _annotate_section_paths(
    sections: list[Section], parent_path: list[str],
) -> None:
    for s in sections:
        path = parent_path + [s.title] if s.level >= 1 else parent_path
        for b in s.blocks:
            # Pydantic is frozen-friendly here only via copy. The IR is
            # mutable so direct assignment works.
            b.location.section_path = list(path)
        _annotate_section_paths(s.children, path)


# ─── IDs ───────────────────────────────────────────────────────────


def _document_id_from_path(path: Path) -> str:
    content = path.read_bytes()
    return "doc_" + hashlib.sha256(content).hexdigest()[:16]


def _make_block_id(
    document_id: str, para_idx: int, text: str, salt: str = "",
) -> str:
    h = hashlib.sha256()
    h.update(document_id.encode())
    h.update(str(para_idx).encode())
    h.update(text.encode())
    if salt:
        h.update(salt.encode())
    return "blk_" + h.hexdigest()[:16]


# Re-exports for the public API.
__all__ = ["parse_docx"]
