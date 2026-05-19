"""Cortex Intake: parsed-document IR for the BATCH mode.

Hierarchy
=========

  ParsedDocument
    └─ Section (recursive: a section may have child sections)
          └─ Block (paragraph, heading, list_item, table_row)

Then, derived from the document via `segment` + `classify`:

  ExtractedRequirement
    ├─ source: SourceLocation         (traceability)
    ├─ text: str                       (the requirement as a sentence)
    ├─ classification: RequirementKind (technical | non_technical | metadata)
    ├─ confidence: float               (extractor's confidence in the classification)
    └─ parent_block_id: str            (link back to the Block it came from)

Every field is strict (`extra="forbid"`). Source locations are
preserved at every level so a user reviewing the extracted set in the
preview UI can click through to the exact paragraph in the original
document.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# ─── Source location (preserved at every level) ────────────────────


class SourceLocation(BaseModel):
    """Where in the original document this came from.

    `page` is 1-indexed for PDFs and `None` for DOCX (which has no
    intrinsic page numbering until rendered). `paragraph_index` is the
    0-indexed position within the page (PDF) or within the document
    body (DOCX). `char_start`/`char_end` are byte offsets into the
    block's text.
    """
    model_config = ConfigDict(extra="forbid")
    page: int | None = Field(default=None, ge=1)
    paragraph_index: int = Field(ge=0)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    section_path: list[str] = Field(default_factory=list)
    """Breadcrumb path through sections (e.g. ["3. Technical",
    "3.2 Security", "3.2.1 SIEM"]). Empty for top-level prose."""


# ─── Block (the atomic content unit) ───────────────────────────────


BlockKind = Literal["heading", "paragraph", "list_item", "table_row", "table"]
"""Block kinds.

table_row — Wave 6 (deprecated for new emission): a row of a table
            flattened to ' | '-joined text. Retained for backwards
            compatibility with stored documents.
table     — Wave E item 2: a structured table block. The Block's
            `text` field is a human-readable rendering for display
            and search; structured cells live on the linked
            `tables` collection of the ParsedDocument keyed by
            block_id.
"""


class Block(BaseModel):
    """One paragraph, heading, list item, or table row.

    Tables are flattened to one Block per row; the row text uses
    " | " as the cell separator. This keeps downstream segmentation
    simple at the cost of losing column structure; for v1 that's an
    acceptable tradeoff. A future wave can lift table_row back into
    structured cells when the regulator-spec workflow needs it.
    """
    model_config = ConfigDict(extra="forbid")
    block_id: str
    kind: BlockKind
    text: str = Field(min_length=1)
    location: SourceLocation
    level: int = Field(default=0, ge=0, le=10)
    """Heading depth (1=H1, 2=H2, ...) for kind='heading';
    list indent depth for 'list_item'; 0 otherwise."""
    style: str | None = None
    """Source style name (DOCX Paragraph.style.name; PDF font heuristic)."""


# ─── Table (Wave E item 2: structured) ─────────────────────────────


class Table(BaseModel):
    """A structured table extracted from a PDF (pdfplumber) or DOCX.

    Linked back to its `Block` (kind='table') via `block_id`. The
    block's text is a flat human-readable rendering of the table;
    `cells` preserves the row × column structure for downstream
    consumers that need it (a capability/tier matrix renderer, for
    instance).
    """
    model_config = ConfigDict(extra="forbid")
    block_id: str
    """The Block.block_id this table is tied to."""
    cells: list[list[str]]
    """Row-major 2D list of cell strings. Cells may be empty strings
    where the source had blank cells; None is never used (round-trip
    via JSON stays unambiguous)."""
    header_row_count: int = Field(default=0, ge=0)
    """Number of leading rows that are header rows. 0 means no
    semantic header — common for narrative tables."""


# ─── Section (hierarchical view) ───────────────────────────────────


class Section(BaseModel):
    """A hierarchical section in the document. Sections are derived
    from heading blocks; the section's children are the blocks that
    appear after the heading and before the next heading at the same
    or shallower level."""
    model_config = ConfigDict(extra="forbid")
    section_id: str
    title: str
    level: int = Field(ge=0, le=10)
    blocks: list[Block] = Field(default_factory=list)
    """Direct content blocks (not in child sections)."""
    children: list["Section"] = Field(default_factory=list)
    location: SourceLocation


# Forward-reference resolution for recursive children.
Section.model_rebuild()


# ─── Parsed document ───────────────────────────────────────────────


SourceFormat = Literal["pdf", "docx"]


class ParsedDocument(BaseModel):
    """Top-level container produced by the parsers."""
    model_config = ConfigDict(extra="forbid")
    document_id: str
    source_filename: str
    source_format: SourceFormat
    parsed_at: datetime
    blocks: list[Block]
    """Flat block list in document order — the canonical sequence."""
    sections: list[Section]
    """Hierarchical view derived from blocks. Top-level sections only;
    descend via `children`."""
    page_count: int | None = None
    """Page count for PDFs; None for DOCX."""
    used_ocr: bool = False
    """True iff the OCR fallback path produced any block."""
    warnings: list[str] = Field(default_factory=list)
    """Non-fatal extraction warnings (encrypted PDF, table found but
    not extracted, etc.)."""
    tables: list[Table] = Field(default_factory=list)
    """Wave E item 2: structured tables extracted from the document.
    Each entry's `block_id` links to the corresponding `Block` (which
    will have kind='table'). Empty when no tables were found or when
    the structural extraction path (pdfplumber) is unavailable —
    table_row blocks may still be present from the heuristic path."""


# ─── Requirement extraction ────────────────────────────────────────


RequirementKind = Literal[
    "technical",
    "non_technical",
    "metadata",
]
"""Coarse classification of an extracted requirement.

- `technical`     A statement of system capability, integration,
                  performance, or non-functional constraint that
                  belongs in the verify pipeline.
- `non_technical` Process, commercial, legal, or organisational
                  language ("the supplier shall provide training").
                  Captured for completeness but not analysed.
- `metadata`      Document chrome: TOC entries, headings, page
                  numbers, contact info, signature lines. Discarded
                  from the batch unless the user manually promotes.
"""


class ExtractedRequirement(BaseModel):
    """One atomic requirement extracted from a ParsedDocument.

    `requirement_id` is content-addressed (sha-256 of document_id +
    source location + text) so re-extracting the same document
    produces stable IDs and the persistence layer can de-duplicate.
    """
    model_config = ConfigDict(extra="forbid")
    requirement_id: str
    document_id: str
    text: str = Field(min_length=1, max_length=4000)
    classification: RequirementKind
    classification_confidence: float = Field(ge=0.0, le=1.0)
    classification_reasons: list[str] = Field(default_factory=list)
    """Human-readable reasons the classifier picked this kind."""
    source: SourceLocation
    parent_block_id: str
    language: Literal["en", "pl"] = "en"
    is_compound_split: bool = False
    """True iff this requirement was split out of a larger compound
    sentence by the segmenter (Wave 6 splitter)."""
    user_edited: bool = False
    """Set by the persistence layer when a user changes the text or
    classification in the preview/edit step."""
    user_excluded: bool = False
    """If True, this requirement is skipped during batch verify.
    Default False — the user can opt out individual requirements."""
    local_context_scope: list[str] = Field(default_factory=list)
    """Wave E: product_ids inferred from the requirement's *local
    context* (section heading + adjacent paragraphs), not the
    requirement text itself. Used by `run_batch` to narrow the verify
    product_scope when the requirement text alone names no product
    — which prevents the "consensus collapse to inconclusive" failure
    mode where 5 of 6 ontology products contribute no_evidence
    verdicts. Empty list means no local context evidence; the runner
    falls back to text-level inference, then to the default scope."""
