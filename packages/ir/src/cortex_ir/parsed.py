"""Parsed document (publication-level structure)."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from cortex_ir.types import Locale, ProductId, PublicationId, Sha256Hex, TopicId


class ParsedTopic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic_id: TopicId
    breadcrumb: list[str] = Field(default_factory=list)
    source_url: HttpUrl
    headings: list[str] = Field(default_factory=list)
    text: str = Field(min_length=1)
    language: Locale


class ParsedDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    publication_id: PublicationId
    product_id: ProductId
    title: str
    source_url: HttpUrl
    content_sha256: Sha256Hex
    topics: list[ParsedTopic] = Field(min_length=1)
