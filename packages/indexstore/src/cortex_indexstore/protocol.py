"""Retrieval and reranking interfaces.

Production wiring:
  - DenseIndex   -> BGE-m3 dense vectors in LanceDB (cosine)
  - LexicalIndex -> BM25 in tantivy
  - Reranker     -> BGE-reranker-v2-m3 cross-encoder

In-memory implementations in cortex_indexstore.inmemory.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from cortex_ir.types import ChunkId, Locale, ProductId


@runtime_checkable
class DenseIndex(Protocol):
    def query(
        self, *,
        query_text: str,
        language: Locale,
        product_filter: list[ProductId],
        top_k: int,
    ) -> list[tuple[ChunkId, float]]: ...


@runtime_checkable
class LexicalIndex(Protocol):
    def query(
        self, *,
        keywords: list[str],
        language: Locale,
        product_filter: list[ProductId],
        top_k: int,
    ) -> list[tuple[ChunkId, float]]: ...


@runtime_checkable
class Reranker(Protocol):
    def score(
        self, *,
        query_text: str,
        chunks: list[tuple[ChunkId, str]],
    ) -> list[tuple[ChunkId, float]]: ...
