"""Stage 5: hybrid retrieval (dense + lexical, RRF-fused).

Uses ManifestStore.get_chunks for a single batched chunk fetch (Wave A
#8) instead of N+1 round-trips.
"""
from __future__ import annotations

from cortex_corpus.manifest import ManifestStore
from cortex_indexstore.protocol import DenseIndex, LexicalIndex
from cortex_pipeline.ir import RetrievalHit, RetrievalHits, RetrievalQuery


def hybrid_retrieve(
    query: RetrievalQuery,
    dense: DenseIndex,
    lexical: LexicalIndex,
    manifest: ManifestStore,
    rrf_k: int = 60,
) -> RetrievalHits:
    dense_hits = dense.query(
        query_text=query.text, language=query.language,
        product_filter=query.product_filter, top_k=query.top_k_dense,
    )
    lexical_hits = lexical.query(
        keywords=query.keywords, language=query.language,
        product_filter=query.product_filter, top_k=query.top_k_lexical,
    )
    fused = _rrf(dense_hits, lexical_hits, k=rrf_k)
    if not fused:
        return RetrievalHits(query=query, hits=[], chunks={})

    # One SQL round-trip for all candidate chunks.
    fused_ids = [cid for cid, _ in fused]
    chunks = manifest.get_chunks(fused_ids)

    hits: list[RetrievalHit] = []
    for i, (cid, score) in enumerate(fused):
        if cid not in chunks:
            continue
        hits.append(RetrievalHit(
            chunk_id=cid, score=score, rank=i + 1, source="fused",
        ))
    return RetrievalHits(query=query, hits=hits, chunks=chunks)


def _rrf(a: list, b: list, k: int = 60) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for rank, (cid, _) in enumerate(a, 1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    for rank, (cid, _) in enumerate(b, 1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: -x[1])
