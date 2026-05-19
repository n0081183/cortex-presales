"""Cortex Intake: BATCH mode pipeline.

Public surface
==============

  parsers
      `parse_pdf(path) -> ParsedDocument`
      `parse_docx(path) -> ParsedDocument`
  extraction
      `extract_requirements(doc, language="en") -> list[ExtractedRequirement]`
      `classify_requirement(text) -> (kind, confidence, reasons)`
  persistence
      `BatchStore.open(db_path)` — SQLite-backed batch store
  batch run
      `run_batch(store, batch_id, engine, ...) -> BatchAggregation`
      `aggregate(results) -> BatchAggregation`
      `infer_product_scope(text) -> list[str]`
  export
      `render_markdown_report(store, batch_id) -> str`
      `export_markdown(store, batch_id, out_path) -> Path`

Preview/edit
============

Preview-before-run is supported via the CLI (`cortex-intake preview`,
`edit`, `extract` subcommands in `cortex_intake.cli`) and directly via
`BatchStore` mutator methods (`update_requirement_text`,
`update_requirement_classification`, `set_excluded`). A JSON-roundtrip
preview file format is not exposed at v1.
"""
from cortex_intake.batch import (
    BatchAggregation, ProgressCallback, aggregate,
    infer_product_scope, run_batch,
)
from cortex_intake.classify import classify_requirement
from cortex_intake.docx_parser import parse_docx
from cortex_intake.export import (
    export_markdown, render_markdown_report, write_markdown_report,
)
from cortex_intake.ir import (
    Block, BlockKind, ExtractedRequirement, ParsedDocument,
    RequirementKind, Section, SourceFormat, SourceLocation,
)
from cortex_intake.ocr import OCRBackend, OCRNotConfigured
from cortex_intake.pdf import parse_pdf
from cortex_intake.persistence import (
    BatchStatus, BatchStore, BatchSummary, BatchVerifyResult,
)
from cortex_intake.segment import (
    extract_requirements, extract_requirements_from_block,
    split_compound, split_sentences,
)

__all__ = [
    # IR
    "Block", "BlockKind", "ExtractedRequirement", "ParsedDocument",
    "RequirementKind", "Section", "SourceFormat", "SourceLocation",
    # Parsers
    "parse_pdf", "parse_docx",
    # OCR
    "OCRBackend", "OCRNotConfigured",
    # Extraction + classification
    "extract_requirements", "extract_requirements_from_block",
    "split_compound", "split_sentences", "classify_requirement",
    # Persistence
    "BatchStore", "BatchSummary", "BatchVerifyResult", "BatchStatus",
    # Run / aggregate
    "run_batch", "aggregate", "BatchAggregation", "ProgressCallback",
    "infer_product_scope",
    # Export
    "render_markdown_report", "write_markdown_report", "export_markdown",
]
