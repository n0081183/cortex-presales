"""Stage 4: retrieval query preparation.

Also exposes `detect_scope_mismatch`: when the requirement explicitly
names products that aren't in the requested product_scope, the
orchestrator short-circuits to inconclusive(scope_mismatch) rather than
silently substituting the scope. This protects against answers
outrunning evidence (verdict labelled for product X based on retrieval
the user asked about product Y).
"""
from __future__ import annotations

from cortex_ir.types import ProductId
from cortex_pipeline.ir import NormalizedClaim, RetrievalQuery

_STOPWORDS = {
    "this", "that", "with", "from", "they", "them", "have", "been",
    "will", "what", "which", "does", "should", "would", "could", "must",
    "into", "about", "their", "there", "than", "then", "when", "where",
    "tylko", "albo", "ponieważ", "który", "która", "które",
}


def detect_scope_mismatch(
    normalized: NormalizedClaim, product_scope: list[ProductId],
) -> tuple[bool, list[ProductId]]:
    """Return (mismatched, mentioned_products).

    Mismatched is True iff the requirement explicitly mentions products
    AND none of them are in the requested scope.
    """
    mentioned = list(normalized.canonical_products)
    if not mentioned:
        return False, []
    intersect = [p for p in product_scope if p in mentioned]
    return (len(intersect) == 0), mentioned


def build_query(
    normalized: NormalizedClaim,
    product_scope: list[ProductId],
    top_k_dense: int = 50,
    top_k_lexical: int = 50,
) -> RetrievalQuery:
    text = normalized.extracted.parsed.raw_text
    keywords = _keywords(normalized)
    mentioned = normalized.canonical_products
    if mentioned:
        intersect = [p for p in product_scope if p in mentioned]
        product_filter = intersect if intersect else list(product_scope)
    else:
        product_filter = list(product_scope)
    return RetrievalQuery(
        text=text,
        keywords=keywords,
        product_filter=product_filter,
        language=normalized.extracted.parsed.language,
        top_k_dense=top_k_dense,
        top_k_lexical=top_k_lexical,
    )


def _keywords(normalized: NormalizedClaim) -> list[str]:
    out: list[str] = []
    out.extend(normalized.canonical_products)
    out.extend(normalized.canonical_capabilities)
    # Wave H item 2: also surface the RAW alias text matched in the
    # requirement, AND its tokenization. Without the tokenization,
    # a multi-word raw_text like "XDR Pro" lands in BM25 as one
    # opaque term that never matches the per-token tf dict; with it,
    # both "xdr" and "pro" become queryable terms. Without the
    # untokenized form, a future phrase-aware retriever would lose
    # the cluster signal — keep both.
    for c in normalized.extracted.capabilities:
        rt = c.raw_text
        out.append(rt)
        if " " in rt:
            out.extend(rt.split())
    for v in normalized.normalized_versions:
        if v.value: out.append(v.value)
        if v.min_value: out.append(v.min_value)
        if v.max_value: out.append(v.max_value)
    for p in normalized.normalized_platforms:
        out.append(p.os_family)
    for tok in normalized.extracted.parsed.tokens:
        if tok.is_alpha and len(tok.normalized) >= 4 and tok.normalized not in _STOPWORDS:
            out.append(tok.normalized)
    seen, dedup = set(), []
    for k in out:
        if k.lower() not in seen:
            seen.add(k.lower()); dedup.append(k)
    return dedup
