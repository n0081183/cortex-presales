"""Export envelope + flattened row schema."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cortex_ir.analysis import AnalysisResult
from cortex_ir.types import ExportId, Sha256Hex, SessionId, UtcDatetime

ExportFormat = Literal["xlsx", "csv", "json"]


class ExportRow(BaseModel):
    """Flat row for spreadsheets. Stable schema across xlsx/csv."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    mode: str
    input_text: str
    language: str
    product_scope_csv: str
    overall_support_kind: str
    overall_confidence: float
    requires_dc_review: bool
    per_product_support_kind_csv: str
    citation_count: int
    citation_urls_csv: str
    created_at: UtcDatetime

    @classmethod
    def from_analysis(cls, a: AnalysisResult) -> "ExportRow":
        urls = [str(c.source_url) for p in a.per_product for c in p.citations]
        return cls(
            run_id=a.run_id,
            mode=a.mode,
            input_text=a.input_text,
            language=a.language,
            product_scope_csv=",".join(a.product_scope),
            overall_support_kind=a.overall_support_kind,
            overall_confidence=a.overall_confidence,
            requires_dc_review=a.requires_dc_review,
            per_product_support_kind_csv=",".join(
                f"{p.product_id}={p.support_kind}" for p in a.per_product
            ),
            citation_count=len(urls),
            citation_urls_csv=";".join(urls),
            created_at=a.created_at,
        )


class ExportEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    export_id: ExportId
    session_id: SessionId
    format: ExportFormat
    file_path: str
    file_sha256: Sha256Hex
    row_count: int = Field(ge=0)
    created_at: UtcDatetime
