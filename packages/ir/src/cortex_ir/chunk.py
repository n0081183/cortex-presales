"""Chunk: the unit of retrieval. Content-addressed for idempotency."""
from __future__ import annotations

import hashlib
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from cortex_ir.types import (
    ChunkId, Locale, ProductId, PublicationId, Sha256Hex, TopicId, UtcDatetime,
)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Chunk(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_id: ChunkId
    publication_id: PublicationId
    topic_id: TopicId
    product_id: ProductId
    source_url: HttpUrl
    breadcrumb: list[str] = Field(default_factory=list)
    language: Locale
    text: str = Field(min_length=1)
    char_offset_start: int = Field(ge=0)
    char_offset_end: int = Field(gt=0)
    content_sha256: Sha256Hex
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _check_offsets(self) -> Self:
        if self.char_offset_end <= self.char_offset_start:
            raise ValueError("char_offset_end must be > char_offset_start")
        return self

    @classmethod
    def compute_id(
        cls, *,
        publication_id: str, topic_id: str,
        char_offset_start: int, char_offset_end: int,
        text: str,
    ) -> str:
        text_sha = _sha256_hex(text.encode("utf-8"))
        key = f"{publication_id}|{topic_id}|{char_offset_start}|{char_offset_end}|{text_sha}"
        return _sha256_hex(key.encode("utf-8"))

    @classmethod
    def compute_content_sha(cls, text: str) -> str:
        return _sha256_hex(text.encode("utf-8"))
