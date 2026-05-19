"""Alternative product recommendation mode.

The four user-facing modes the UI shows are VERIFY, GENERATE, BATCH,
and RECOMMEND. The first three return evidence-grounded verdicts or
drafts; RECOMMEND is intentionally different — it's an exploratory
"which Cortex products might fit this need?" lookup.

Why a separate mode and not just an unfiltered VERIFY:
  * VERIFY's confidence calibration assumes a known product scope.
    Running it across all products gives confusing numbers.
  * The user is asking a different question. VERIFY asks "does X
    support Y?" — yes/no with evidence. RECOMMEND asks "what's worth
    looking at?" — top candidates with reasons.
  * Because it's exploratory, the UI surfaces a permanent warning
    banner in this mode (see the UI's `RecommendBanner` component).

Implementation: run a dense + lexical retrieval over the full corpus
(no product filter), then group hits by `chunk.product_id`, then rank
products by aggregate score. Top-K product candidates come back with
a representative snippet from their best-matching chunk.
"""
from __future__ import annotations

from collections import defaultdict

from cortex_pipeline.orchestrator import VerifyEngine

from cortex_web.schemas import RecommendCandidate


def recommend_products(
    engine: VerifyEngine,
    *,
    input_text: str,
    language: str,
    top_k: int = 5,
) -> list[RecommendCandidate]:
    """Top-K product candidates for an input. Order is by aggregate
    retrieval score (sum of normalized dense + lexical scores)."""
    # Dense + lexical across all products. We don't run the full
    # 12-stage VERIFY pipeline — just the retrieval head.
    dense_hits = engine.dense.query(
        query_text=input_text, language=language,
        product_filter=[], top_k=50,
    )
    # Crude keyword extraction: token set from the input.
    import re
    keywords = list(set(re.findall(r"\w+", input_text.lower())))[:20]
    lexical_hits = engine.lexical.query(
        keywords=keywords, language=language,
        product_filter=[], top_k=50,
    )

    # Map chunk_id -> aggregate score
    score_by_chunk: dict[str, float] = defaultdict(float)
    for cid, score in dense_hits:
        score_by_chunk[cid] += score
    for cid, score in lexical_hits:
        # Lexical scores aren't unit-bounded; scale roughly to [0, 1].
        score_by_chunk[cid] += min(1.0, score / 10.0)

    if not score_by_chunk:
        return []

    # Fetch the chunks we need to know product_id + snippet.
    chunks = engine.manifest.get_chunks(list(score_by_chunk.keys()))
    by_product: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for cid, score in score_by_chunk.items():
        c = chunks.get(cid)
        if c is None:
            continue
        by_product[c.product_id].append((cid, score))

    # Rank products
    candidates: list[RecommendCandidate] = []
    for product_id, hits in by_product.items():
        hits.sort(key=lambda x: -x[1])
        top_cid, top_score = hits[0]
        top_chunk = chunks.get(top_cid)
        aggregate = sum(s for _, s in hits)
        # Snippet: first ~200 chars of the top chunk's text.
        snippet = (top_chunk.text[:240] + "…") if top_chunk and len(top_chunk.text) > 240 else (top_chunk.text if top_chunk else "")
        # Display name — fall back to product_id when ontology lookup fails.
        display = product_id
        try:
            for p in engine.ontology.products:
                if p.id == product_id:
                    display = p.label_en
                    break
        except Exception:  # noqa: BLE001
            pass
        candidates.append(RecommendCandidate(
            product_id=product_id,
            display_name=display,
            score=round(aggregate, 4),
            hit_count=len(hits),
            top_snippet=snippet,
            top_chunk_id=top_cid,
        ))
    candidates.sort(key=lambda c: -c.score)
    return candidates[:top_k]
