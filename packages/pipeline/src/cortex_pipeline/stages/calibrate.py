"""Stage 10: verdict calibration.

Priority gates run in order:
  1. Unresolved domain terms    -> inconclusive(unresolved_terms)
  2. No claims                  -> inconclusive(no_evidence)
  3. Contradictions present     -> inconclusive(contradictions)
  4. No support-hint fired      -> inconclusive(low_confidence)
  5. Posterior below threshold  -> inconclusive(low_confidence)
  Else                          -> argmax over Bayesian posterior

Confidence (Wave C):
    confidence = max P(y | claims)
        where P(y | claims) ∝ P(y) · Π_c P(c | y)^{w_c}

    The posterior is computed by
    `cortex_pipeline.stages.calibrate_bayes.summarize_posterior`. The
    diagonal-heavy 5×5 confusion matrix and the per-claim weight sigmoid
    have a handful of tunable hyperparameters (see `LikelihoodParams`);
    defaults are selected by `eval/tune.py` against the gold set.

The previous Wave-A weighted-sum formula
    conf = 0.40·rerank + 0.25·agreement + 0.15·recency + 0.20·coverage
is retired; its components are still surfaced in `confidence_components`
for backwards-compatible audit display, alongside the new
`posterior_top` value.

Confirmed-unsupported floor (Wave A #6) is preserved: when the
posterior picks "unsupported" AND at least one claim came from an
explicit_negation_* extractor, confidence is floored at 0.65.

Scope mismatch is materialised by the orchestrator via
`make_scope_mismatch_output`, which constructs an inconclusive verdict
without invoking the rest of the pipeline.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timezone

from cortex_ir.analysis import CitationRef, RuleFiring, SupportKind
from cortex_ir.chunk import Chunk
from cortex_pipeline.ir import (
    CalibrationOutput, Contradiction, EvidenceClaim, InconclusiveReason,
    NormalizedClaim, Polarity, RankedEvidence, RuleApplication,
    VerdictReasoning,
)
from cortex_pipeline.stages.calibrate_bayes import (
    DEFAULT_PARAMS, LikelihoodParams, summarize_posterior,
)

_DEFAULT_THRESHOLDS = {"inconclusive_below": 0.45, "high_confidence_above": 0.70}
_DEFAULT_WEIGHTS = {
    "rerank_quality": 0.40, "evidence_agreement": 0.25,
    "recency": 0.15, "coverage": 0.20,
}

_EXPLICIT_NEGATION_RULES = frozenset({
    "explicit_negation_en", "explicit_negation_pl",
})
_CONFIRMED_UNSUPPORTED_FLOOR = 0.65

# Match against the end of an excerpt: a trailing space + an alphanumeric
# fragment that's clearly a word getting truncated mid-stream. We use
# this to detect when we should snap back to the last whitespace boundary.
_SENT_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=\S)")


def calibrate_verdicts(
    ranked: RankedEvidence,
    claims: list[EvidenceClaim],
    applications: list[RuleApplication],
    contradictions: list[Contradiction],
    normalized: NormalizedClaim,
    product_scope: list[str],
    thresholds: dict[str, float] | None = None,
    weights: dict[str, float] | None = None,
) -> CalibrationOutput:
    th = {**_DEFAULT_THRESHOLDS, **(thresholds or {})}
    w = {**_DEFAULT_WEIGHTS, **(weights or {})}

    by_product: dict[str, list[EvidenceClaim]] = defaultdict(list)
    for c in claims:
        if c.product_mentioned in product_scope:
            by_product[c.product_mentioned].append(c)

    contradictions_by_product: dict[str, list[Contradiction]] = defaultdict(list)
    for ct in contradictions:
        contradictions_by_product[ct.product_id].append(ct)

    apps_by_claim: dict[str, list[RuleApplication]] = defaultdict(list)
    for a in applications:
        apps_by_claim[a.claim_id].append(a)

    reasonings = [
        _calibrate_one(
            pid, by_product.get(pid, []), ranked.chunks,
            contradictions_by_product.get(pid, []),
            apps_by_claim, normalized, th, w,
        )
        for pid in product_scope
    ]

    sk, conf, dc = _aggregate(reasonings)
    return CalibrationOutput(
        per_product=reasonings,
        overall_support_kind=sk,
        overall_confidence=conf,
        requires_dc_review=dc,
    )


def make_scope_mismatch_output(
    product_scope: list[str],
    mentioned_products: list[str],
) -> CalibrationOutput:
    """Construct an inconclusive(scope_mismatch) verdict per product.

    Used by the orchestrator when the requirement explicitly names
    products that don't intersect the requested scope.
    """
    reasonings = [
        VerdictReasoning(
            product_id=pid,
            support_kind="inconclusive",
            confidence=0.0,
            inconclusive_reason="scope_mismatch",
            requires_dc_review=True,
            citations=[],
            rule_trace=[],
            downgrade_reasons=[
                "requirement mentioned product(s) "
                f"{mentioned_products!r} which are not in requested scope "
                f"{product_scope!r}",
            ],
            unresolved_terms=[],
            confidence_components=_zero_components(),
            contradictions=[],
        )
        for pid in product_scope
    ]
    return CalibrationOutput(
        per_product=reasonings,
        overall_support_kind="inconclusive",
        overall_confidence=0.0,
        requires_dc_review=True,
    )


def _calibrate_one(
    product_id: str,
    claims: list[EvidenceClaim],
    chunks_map: dict[str, Chunk],
    contradictions: list[Contradiction],
    apps_by_claim: dict[str, list[RuleApplication]],
    normalized: NormalizedClaim,
    th: dict[str, float],
    w: dict[str, float],
) -> VerdictReasoning:
    # Gate 1: unresolved terminology
    if normalized.unresolved_terms:
        return _inconclusive(
            product_id, "unresolved_terms",
            confidence=0.0,
            unresolved=list(normalized.unresolved_terms),
            citations=[], rule_trace=[],
            downgrade_reasons=[
                "unresolved domain terms: " + ", ".join(normalized.unresolved_terms),
            ],
            components=_zero_components(),
            contradictions=[],
            requires_dc_review=True,
        )

    # Gate 2: no evidence at all
    if not claims:
        return _inconclusive(
            product_id, "no_evidence",
            confidence=0.0, unresolved=[],
            citations=[], rule_trace=[],
            downgrade_reasons=["no chunks matched the requirement"],
            components=_zero_components(),
            contradictions=contradictions,
            requires_dc_review=True,
        )

    # Gate 3: contradictions (capability-scoped per Wave A #3)
    if contradictions:
        return _inconclusive(
            product_id, "contradictions",
            confidence=0.40, unresolved=[],
            citations=_build_citations(claims, chunks_map, limit=6),
            rule_trace=[
                RuleFiring(
                    rule_id="contradiction_detected",
                    chunk_id=_pad_chunk_id(claims[0].chunk_id),
                    matched_text=c.description[:400],
                    score_adjustment=-0.2,
                )
                for c in contradictions[:3]
            ],
            downgrade_reasons=[
                f"{len(contradictions)} contradictory claim pair(s) detected",
            ],
            components={"rerank": 0.5, "agreement": 0.0,
                        "recency": 0.5, "coverage": 0.5,
                        "posterior_top": 0.0},
            contradictions=list(contradictions),
            requires_dc_review=True,
        )

    # Gate 4 (Wave E item 5): capability-mismatch.
    #
    # When the requirement asks about a specific capability and ALL
    # evidence claims are about a different capability AND the
    # evidence text shares no content tokens with the requirement,
    # the model must NOT confidently answer — the corpus is on a
    # different topic entirely.
    #
    # The text-overlap guard prevents false positives when the
    # capability labels diverge (e.g. requirement maps to
    # `integration_required` while evidence maps to `soar_playbook`)
    # but the question is genuinely answered — those cases pass
    # because the evidence text contains the requirement's content
    # tokens ("playbooks", "integration", …).
    #
    # Conditions (ALL must hold for the gate to fire):
    #   - requirement resolved at least one canonical capability
    #   - evidence has at least one resolved canonical capability
    #   - the requirement and evidence capability sets are disjoint
    #   - no content token from the requirement appears in any
    #     evidence chunk's text (product names + stopwords excluded)
    req_caps = set(normalized.canonical_capabilities or [])
    ev_caps = {c.canonical_capability for c in claims
               if c.canonical_capability}
    if req_caps and ev_caps and req_caps.isdisjoint(ev_caps):
        req_tokens = _content_tokens(normalized.extracted.parsed.raw_text)
        ev_text = " ".join(
            chunks_map[c.chunk_id].text.lower()
            for c in claims if c.chunk_id in chunks_map
        )
        if not _any_token_in_text(req_tokens, ev_text):
            return _inconclusive(
                product_id, "capability_mismatch",
                confidence=0.10, unresolved=[],
                citations=_build_citations(claims, chunks_map, limit=4),
                rule_trace=[],
                downgrade_reasons=[
                    f"requirement asks about {sorted(req_caps)!s}; "
                    f"evidence is about {sorted(ev_caps)!s}; "
                    f"no shared content tokens",
                ],
                components={"rerank": 0.2, "agreement": 0.0,
                            "recency": 0.2, "coverage": 0.0,
                            "posterior_top": 0.0},
                contradictions=[],
                requires_dc_review=True,
            )

    # ─── Wave C: Bayesian posterior over support_kinds ─────────────
    # We still require AT LEAST one claim with a usable support_hint
    # before computing a posterior — the "no support-hint fired" gate
    # below is a hard guard against degenerate empty-evidence paths.
    hinted_claims = [c for c in claims if c.support_hint is not None]
    if not hinted_claims:
        return _inconclusive(
            product_id, "low_confidence",
            confidence=0.30, unresolved=[],
            citations=_build_citations(claims, chunks_map, limit=4),
            rule_trace=[],
            downgrade_reasons=["no support-hint claim extractors fired"],
            components={"rerank": 0.3, "agreement": 0.0,
                        "recency": 0.3, "coverage": 0.3,
                        "posterior_top": 0.0},
            contradictions=[],
            requires_dc_review=True,
        )

    posterior = summarize_posterior(
        hinted_claims,
        requirement_polarity=normalized.polarity,
        params=DEFAULT_PARAMS,
    )
    top_sk = posterior.top_kind
    posterior_confidence = posterior.confidence

    # Components carry forward for audit + UI display. We keep the old
    # names so downstream consumers don't break; `posterior_top` is the
    # new Bayesian confidence.
    rerank_quality = sum(c.rerank_score for c in claims) / len(claims)
    recency = _recency_score(claims, chunks_map)
    coverage = _coverage_score(normalized, claims)  # polarity-aware
    # Evidence agreement is now the posterior concentration on the top
    # kind vs. the next-best — a Bayesian-native analogue of the old
    # rerank-weighted vote share.
    sorted_post = sorted(posterior.posterior.values(), reverse=True)
    agreement = (
        (sorted_post[0] - sorted_post[1])
        if len(sorted_post) >= 2 else sorted_post[0]
    )

    components = {
        "rerank": round(rerank_quality, 4),
        "agreement": round(agreement, 4),
        "recency": round(recency, 4),
        "coverage": round(coverage, 4),
        "posterior_top": round(posterior_confidence, 4),
    }
    confidence = posterior_confidence

    rule_trace: list[RuleFiring] = []
    adjustment = 0.0
    for c in claims:
        for app in apps_by_claim.get(c.claim_id, []):
            adjustment += app.score_adjustment
            rule_trace.append(RuleFiring(
                rule_id=app.rule_id, chunk_id=app.chunk_id,
                matched_text=app.reason[:400],
                score_adjustment=app.score_adjustment,
            ))
    confidence = max(0.0, min(1.0, confidence + adjustment * 0.1))

    # Wave A #6: confirmed-unsupported floor.
    floor_applied = False
    if top_sk == "unsupported":
        has_explicit_negation = any(
            c.rule_id in _EXPLICIT_NEGATION_RULES
            and c.support_hint == "unsupported"
            for c in claims
        )
        if has_explicit_negation and confidence < _CONFIRMED_UNSUPPORTED_FLOOR:
            confidence = _CONFIRMED_UNSUPPORTED_FLOOR
            floor_applied = True
            rule_trace.append(RuleFiring(
                rule_id="confirmed_unsupported_floor",
                chunk_id=_pad_chunk_id(claims[0].chunk_id),
                matched_text=(
                    "explicit textual negation present; "
                    f"confidence floored at {_CONFIRMED_UNSUPPORTED_FLOOR:.2f}"
                ),
                score_adjustment=0.0,
            ))

    # Gate 5: low confidence
    if confidence < th["inconclusive_below"]:
        return _inconclusive(
            product_id, "low_confidence",
            confidence=confidence, unresolved=[],
            citations=_build_citations(claims, chunks_map, limit=4),
            rule_trace=rule_trace,
            downgrade_reasons=[
                f"confidence {confidence:.2f} below threshold "
                f"{th['inconclusive_below']:.2f}",
            ],
            components=components,
            contradictions=[],
            requires_dc_review=True,
        )

    requires_dc_review = (
        confidence < th["high_confidence_above"] or top_sk == "unsupported"
    )
    return VerdictReasoning(
        product_id=product_id,
        support_kind=top_sk,
        confidence=round(confidence, 4),
        inconclusive_reason=None,
        requires_dc_review=requires_dc_review,
        citations=_build_citations(claims, chunks_map, limit=4),
        rule_trace=rule_trace,
        downgrade_reasons=(
            ["confirmed_unsupported_floor applied"] if floor_applied else []
        ),
        unresolved_terms=[],
        confidence_components=components,
        contradictions=[],
    )


def _inconclusive(
    product_id: str, reason: InconclusiveReason, *,
    confidence: float, unresolved: list[str],
    citations: list[CitationRef], rule_trace: list[RuleFiring],
    downgrade_reasons: list[str], components: dict[str, float],
    contradictions: list[Contradiction], requires_dc_review: bool,
) -> VerdictReasoning:
    return VerdictReasoning(
        product_id=product_id, support_kind="inconclusive",
        confidence=round(confidence, 4),
        inconclusive_reason=reason,
        requires_dc_review=requires_dc_review,
        citations=citations, rule_trace=rule_trace,
        downgrade_reasons=downgrade_reasons,
        unresolved_terms=unresolved,
        confidence_components=components,
        contradictions=contradictions,
    )


def _zero_components() -> dict[str, float]:
    return {"rerank": 0.0, "agreement": 0.0, "recency": 0.0,
            "coverage": 0.0, "posterior_top": 0.0}


def _build_citations(
    claims: list[EvidenceClaim], chunks_map: dict[str, Chunk], limit: int = 4,
) -> list[CitationRef]:
    """Build citations with sentence-aligned excerpts (Wave A #5).

    The `excerpt` field is the sentence(s) of the chunk that contain the
    matched span, snapped to sentence boundaries — no leading punctuation,
    no mid-word truncation. The `matched_span` records the tight
    extractor window for traceability.
    """
    out: list[CitationRef] = []
    seen: set[str] = set()
    for c in sorted(claims, key=lambda c: -c.rerank_score):
        if c.chunk_id in seen: continue
        chunk = chunks_map.get(c.chunk_id)
        if chunk is None: continue
        seen.add(c.chunk_id)
        excerpt = _snap_to_sentence(
            chunk.text, c.matched_char_start, c.matched_char_end,
        )
        if len(excerpt) > 600:
            # Defensive: very long sentences still need bounding. Trim to
            # last whitespace before the limit to avoid mid-word cut.
            cut = excerpt[:600].rfind(" ")
            if cut > 400:
                excerpt = excerpt[:cut] + " …"
            else:
                excerpt = excerpt[:600] + "…"
        out.append(CitationRef(
            source_url=str(chunk.source_url),
            publication_id=chunk.publication_id,
            topic_id=chunk.topic_id,
            chunk_id=chunk.chunk_id,
            excerpt=excerpt,
            breadcrumb=list(chunk.breadcrumb),
            matched_span=(c.matched_char_start, c.matched_char_end),
        ))
        if len(out) >= limit: break
    return out


def _snap_to_sentence(text: str, start: int, end: int) -> str:
    """Return the smallest set of complete sentences from `text` that
    covers [start, end). Snaps to .!? boundaries and trims surrounding
    whitespace. Falls back to chunk_text when sentence splitting can't
    bracket the span (shouldn't happen, but be defensive)."""
    if not text:
        return ""
    sentences: list[tuple[int, int]] = []
    cursor = 0
    for m in _SENT_BOUNDARY_RE.finditer(text):
        sentences.append((cursor, m.start()))
        cursor = m.end()
    sentences.append((cursor, len(text)))
    covering: list[tuple[int, int]] = [
        (s, e) for (s, e) in sentences
        if not (e <= start or s >= end)
    ]
    if not covering:
        return text[start:end].strip()
    snap_start = covering[0][0]
    snap_end = covering[-1][1]
    return text[snap_start:snap_end].strip()


def _recency_score(claims, chunks_map):
    now = datetime.now(timezone.utc)
    scores: list[float] = []
    for c in claims:
        ch = chunks_map.get(c.chunk_id)
        if ch is None: continue
        age_days = max(0, (now - ch.created_at).days)
        scores.append(max(0.1, 1.0 - age_days / 365.0))
    return sum(scores) / len(scores) if scores else 0.5


def _coverage_score(normalized: NormalizedClaim, claims) -> float:
    """Polarity-aware coverage (Wave A #7).

    When the requirement is positive or interrogative, only positive
    claims count toward "covered". A negative-only corpus for a positive
    ask should NOT register as 100% covered — the supported coverage is
    zero, the negative evidence shows up separately as the unsupported
    verdict path.
    """
    polarity: Polarity = normalized.polarity
    exclude_negatives = polarity in ("positive", "interrogative")
    relevant_claims = [
        c for c in claims
        if not (exclude_negatives and c.polarity == "negative")
    ]
    needs, has = 0, 0
    for cap in normalized.canonical_capabilities:
        needs += 1
        if any(cap.lower() in c.matched_text.lower() for c in relevant_claims):
            has += 1
    for v in normalized.normalized_versions:
        needs += 1
        if any(v.field == ev.field
               for c in relevant_claims for ev in c.version_mentions):
            has += 1
    if needs == 0:
        return 0.6
    return has / needs


def _aggregate(reasonings) -> tuple[SupportKind, float, bool]:
    if not reasonings: return "inconclusive", 0.0, True
    confs = [r.confidence for r in reasonings]
    requires_dc = any(r.requires_dc_review for r in reasonings)
    if any(r.support_kind == "inconclusive" for r in reasonings):
        sk: SupportKind = "inconclusive"
    elif any(r.support_kind == "unsupported" for r in reasonings):
        sk = "unsupported"
    elif any(r.support_kind == "partial" for r in reasonings):
        sk = "partial"
    else:
        sk = Counter(r.support_kind for r in reasonings).most_common(1)[0][0]
    return sk, round(sum(confs) / len(confs), 4), requires_dc


def _pad_chunk_id(s: str) -> str:
    return (s + "0" * 64)[:64]


# ─── Wave E item 5: capability-mismatch helpers ───────────────────


# Tokens to ignore when checking text overlap. Includes generic English
# question/modal words, common capability-predicate verbs in both
# languages (these are TOO generic to count as a content signal — what
# we want to know is whether the *noun* / domain term overlaps), and
# known Cortex product names.
_STOPWORDS_OVERLAP = frozenset({
    # English question / function words
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "do", "does", "did", "have", "has", "had", "can", "could", "shall",
    "should", "will", "would", "must", "may", "might", "of", "in", "on",
    "at", "by", "for", "with", "to", "from", "and", "or", "not", "no",
    "this", "that", "these", "those", "it", "its", "as", "if", "any",
    "all", "what", "which", "who", "how", "why", "when", "where",
    "via", "through", "into", "out", "up", "down", "over", "under",
    "between", "across", "than", "so", "such", "but", "nor", "yet",
    "out-of-the-box", "box", "natively", "native",
    # Generic capability predicates (English)
    "support", "supports", "supported", "supporting",
    "provide", "provides", "provided", "providing",
    "include", "includes", "included", "including",
    "offer", "offers", "offered", "offering",
    "enable", "enables", "enabled", "enabling",
    "deliver", "delivers", "delivered", "delivering",
    # Polish question / function words
    "czy", "i", "z", "ze", "w", "we", "na", "do", "od", "po", "przez",
    "jest", "są", "być", "to", "tym", "tej", "ten", "ta",
    "natywnie", "natywny",
    # Generic capability predicates (Polish)
    "obsługuje", "obsługują", "obsługiwać", "obsługiwany",
    "zapewnia", "zapewniają", "zapewnić",
    "dostarcza", "dostarczają", "dostarczać",
    "zawiera", "zawierają", "zawierać",
    "umożliwia", "umożliwiają", "umożliwiać",
    # Cortex product names
    "cortex", "xsiam", "xdr", "xsoar", "xpanse", "agentix",
})


def _content_tokens(text: str) -> set[str]:
    """Extract lower-case content tokens from `text`.

    Used by the capability-mismatch gate to compare requirement and
    evidence on a shared-vocabulary basis. Filters out stopwords,
    product names, and punctuation; preserves multi-letter alpha
    tokens of length ≥3.
    """
    out: set[str] = set()
    for raw in text.lower().split():
        # Strip surrounding punctuation but keep internal hyphens
        # (e.g. "real-time").
        tok = raw.strip(".,;:!?()\"'[]")
        if len(tok) < 3:
            continue
        if tok in _STOPWORDS_OVERLAP:
            continue
        if not any(ch.isalpha() for ch in tok):
            continue
        out.add(tok)
    return out


def _any_token_in_text(tokens: set[str], text_lower: str) -> bool:
    """True if any token in `tokens` appears as a substring of
    `text_lower`. Substring (not word-boundary) by design — we want
    "playbook" to match "playbooks", "deploy" to match "deployment"."""
    if not tokens or not text_lower:
        return False
    return any(t in text_lower for t in tokens)
