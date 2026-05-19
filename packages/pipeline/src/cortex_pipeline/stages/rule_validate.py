"""Stage 8: logic/rule validation.

Only emits RuleApplications that have a non-zero effect on the
verdict. No-op rules (polarity_align, polarity_neutral_question) were
audit log spam and were removed in Wave A #9 — the audit log now only
records the version_match outcome, which is the one application that
actually shifts confidence.
"""
from __future__ import annotations

from cortex_pipeline.ir import (
    EvidenceClaim, NormalizedClaim, RuleApplication, VersionConstraint,
)


def validate_rules(
    claims: list[EvidenceClaim], normalized: NormalizedClaim,
) -> list[RuleApplication]:
    apps: list[RuleApplication] = []
    req_versions = normalized.normalized_versions
    if not req_versions:
        return apps
    for c in claims:
        if not c.version_mentions:
            continue
        ok, reason = _versions_compatible(req_versions, c.version_mentions)
        apps.append(RuleApplication(
            rule_id="version_match",
            claim_id=c.claim_id,
            chunk_id=c.chunk_id,
            fired=ok,
            score_adjustment=0.10 if ok else -0.30,
            reason=reason,
        ))
    return apps


def _versions_compatible(
    req: list[VersionConstraint], evi: list[VersionConstraint],
) -> tuple[bool, str]:
    for r in req:
        for e in evi:
            if r.field != e.field:
                continue
            if not _ranges_overlap(r, e):
                return False, (
                    f"version mismatch on {r.field}: req={r.raw_text!r} "
                    f"evi={e.raw_text!r}"
                )
    return True, "versions compatible or unconstrained"


def _ranges_overlap(a: VersionConstraint, b: VersionConstraint) -> bool:
    a_lo, a_hi = _bounds(a)
    b_lo, b_hi = _bounds(b)
    if a_lo is not None and b_hi is not None and a_lo > b_hi:
        return False
    if b_lo is not None and a_hi is not None and b_lo > a_hi:
        return False
    return True


def _bounds(v: VersionConstraint) -> tuple[float | None, float | None]:
    def f(s: str | None) -> float | None:
        if s is None: return None
        try: return float(s.split(".")[0])
        except (ValueError, IndexError): return None
    if v.op == "range": return f(v.min_value), f(v.max_value)
    if v.op == "eq": x = f(v.value); return x, x
    if v.op == "ge": return f(v.value), None
    if v.op == "gt": x = f(v.value); return (x + 1 if x is not None else None), None
    if v.op == "le": return None, f(v.value)
    if v.op == "lt": x = f(v.value); return None, (x - 1 if x is not None else None)
    return None, None
