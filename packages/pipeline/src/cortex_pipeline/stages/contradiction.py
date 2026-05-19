"""Stage 9: contradiction scan.

Capability-scoped: claims are grouped by (product_id, canonical_capability)
before pairwise comparison. native(UEBA) and unsupported(z/OS) for the
same product are NOT contradictory — they're about different topics.
Only same-(product, capability) disagreement counts.

Claims with no resolved canonical_capability are excluded from the scan;
they can't be checked for capability-level contradiction.
"""
from __future__ import annotations

from collections import defaultdict

from cortex_pipeline.ir import Contradiction, EvidenceClaim

# Pairs that count as contradiction. {native, partial} is NOT here —
# "natively supported with limited Linux coverage" is one coherent
# statement, not two contradictory ones.
_INCOMPATIBLE: frozenset[frozenset[str]] = frozenset({
    frozenset(("native", "unsupported")),
    frozenset(("integration", "unsupported")),
    frozenset(("bundle", "unsupported")),
    frozenset(("partial", "unsupported")),
})


def scan_contradictions(claims: list[EvidenceClaim]) -> list[Contradiction]:
    """Group claims by (product, capability) and surface incompatible pairs."""
    by_pc: dict[tuple[str, str], list[EvidenceClaim]] = defaultdict(list)
    for c in claims:
        if c.product_mentioned is None or c.canonical_capability is None:
            continue
        by_pc[(c.product_mentioned, c.canonical_capability)].append(c)

    out: list[Contradiction] = []
    for (pid, _cap), ps in by_pc.items():
        # Consider the top-4 reranked claims for this (product, capability).
        top = sorted(ps, key=lambda c: -c.rerank_score)[:4]
        for i, a in enumerate(top):
            for b in top[i + 1:]:
                if a.support_hint is None or b.support_hint is None:
                    continue
                if a.support_hint == b.support_hint:
                    continue
                if frozenset((a.support_hint, b.support_hint)) in _INCOMPATIBLE:
                    out.append(Contradiction(
                        product_id=pid,
                        claim_a_id=a.claim_id, claim_b_id=b.claim_id,
                        a_says=a.support_hint, b_says=b.support_hint,
                        description=(
                            f"product={pid} capability={a.canonical_capability}: "
                            f"chunk {a.chunk_id[:8]}.. asserts {a.support_hint}; "
                            f"chunk {b.chunk_id[:8]}.. asserts {b.support_hint}"
                        ),
                    ))
    return out
