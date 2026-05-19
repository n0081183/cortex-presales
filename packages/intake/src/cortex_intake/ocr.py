"""OCR fallback backend.

The default backend is `_DefaultOCRStub`, which raises
`OCRNotConfigured` from `extract_page_text`. The parser catches this
and records a warning on the affected page; non-scanned PDFs are
unaffected.

To enable OCR, implement `OCRBackend` and pass it to `parse_pdf`:

    from cortex_intake.pdf import parse_pdf

    class TesseractOCR(OCRBackend):
        def extract_page_text(self, path: Path, page: int) -> str:
            import pytesseract, pdf2image
            images = pdf2image.convert_from_path(
                str(path), first_page=page, last_page=page,
            )
            return pytesseract.image_to_string(images[0])

    parsed = parse_pdf(my_path, ocr=TesseractOCR())

A working Tesseract integration is out of scope for v1 — it requires
native Tesseract binaries and a heavyweight pdf-to-image step that
adds substantial dependency weight to the intake package. The
abstraction is here so the integration is a future drop-in.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol


class OCRNotConfigured(RuntimeError):
    """Raised by the default OCR stub when a page needs OCR but no
    backend has been wired."""


class OCRBackend(Protocol):
    """Pluggable OCR backend.

    Implementations must be safe to call concurrently and must not
    mutate the input PDF. Pages are 1-indexed.
    """
    def extract_page_text(self, path: Path, page: int) -> str:
        ...


class _DefaultOCRStub:
    """Default backend: raises OCRNotConfigured.

    This is intentionally not the production answer — it's the
    fail-loud default so callers know they're hitting an unconfigured
    pathway. The PDF parser handles this gracefully and records a
    per-page warning rather than crashing the parse.
    """
    def extract_page_text(self, path: Path, page: int) -> str:  # noqa: ARG002
        raise OCRNotConfigured(
            "No OCR backend configured. Inject one via "
            "parse_pdf(..., ocr=YourOCRBackend()). See cortex_intake.ocr "
            "for the protocol and a Tesseract example."
        )


__all__ = ["OCRBackend", "OCRNotConfigured", "_DefaultOCRStub"]
