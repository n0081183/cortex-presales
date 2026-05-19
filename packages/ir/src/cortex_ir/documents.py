"""Document registry record. One per cortex-docs-sync publication HTML."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from cortex_ir.types import ProductId, PublicationId, Sha256Hex, UtcDatetime

DocumentState = Literal["synced", "parsed", "indexed", "error"]


class DocumentRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    publication_id: PublicationId
    product_id: ProductId
    title: str = Field(min_length=1)
    source_url: HttpUrl
    local_path: str = Field(min_length=1,
                            description="Path relative to corpus_docs root.")
    last_tech_change: UtcDatetime | None = Field(
        default=None,
        description="ft:lastTechChange from FluidTopics — drives the diff.",
    )
    content_sha256: Sha256Hex | None = None
    state: DocumentState
    error_message: str | None = None
    last_synced_at: UtcDatetime
    last_parsed_at: UtcDatetime | None = None
    last_indexed_at: UtcDatetime | None = None
