"""Stage 6: cross-encoder reranking. Top-K by rerank_score."""
from __future__ import annotations

from cortex_indexstore.protocol import Reranker
from cortex_pipeline.ir import RankedChunk, RankedEvidence, RetrievalHits


def rerank_chunks(
    hits: RetrievalHits,
    reranker: Reranker,
    top_k: int = 10,
) -> RankedEvidence:
    if not hits.hits:
        return RankedEvidence(query=hits.query, ranked=[], chunks={})
    pairs = [(h.chunk_id, hits.chunks[h.chunk_id].text) for h in hits.hits]
    scored = dict(reranker.score(query_text=hits.query.text, chunks=pairs))
    fused = {h.chunk_id: h.score for h in hits.hits}
    rows = sorted(
        ((cid, scored.get(cid, 0.0), fused.get(cid, 0.0))
         for cid, _ in pairs),
        key=lambda x: -x[1],
    )[:top_k]
    ranked = [
        RankedChunk(chunk_id=cid, rerank_score=rs,
                    fused_retrieval_score=fs, rank=i + 1)
        for i, (cid, rs, fs) in enumerate(rows)
    ]
    return RankedEvidence(
        query=hits.query, ranked=ranked,
        chunks={cid: hits.chunks[cid] for cid, _, _ in rows},
    )
