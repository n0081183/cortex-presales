"""Wave F item 2: operator-facing stats over an audit log.

The eval surface (eval/runner.py, eval/replay.py) answers
'does the model produce correct verdicts on labelled cases?'
This module answers a different question:

    'is the model healthy on the last N real runs?'

It reads an existing audit.sqlite — no schema changes required —
and aggregates per-stage timings, gate firing rates, scope-hint
hit rates, and confidence distributions.

CLI
===

    python -m cortex_audit.stats /path/to/audit.sqlite
    python -m cortex_audit.stats /path/to/audit.sqlite --since 2026-05-01T00:00:00
    python -m cortex_audit.stats /path/to/audit.sqlite --format json

Sections of the report
======================

1. Per-stage timings: count, p50, p95, p99, max (ms) for every stage
   that recorded duration_ms. Stages emitted before Wave F
   instrumentation (duration_ms=None) are counted but timing-stats
   are skipped for them.

2. Gate firing rates: how many runs ended inconclusive, broken
   down by which gate stopped them. Inferred from the final
   calibrate IR's per_product downgrade_reasons using the same
   pattern-match logic as eval/runner.py:_infer_reason. Plus
   pseudo-stages 'scope_mismatch' and 'stage_timeout' which are
   directly observable as audit rows.

3. Scope-hint hit rate: counts runs where the resolved
   product_scope (from run_meta) was narrower than the full
   ontology — that means either the requirement text named a
   product OR the local-context scope hint fired. Without a
   richer signal we can't distinguish those two narrowings; the
   stats surface notes that ambiguity and the BatchStore can be
   joined separately for BATCH-mode runs.

4. Confidence histogram: 10-bucket histogram over
   overall_confidence from analysis_result IRs, plus
   inconclusive / decisive counts.

Schema note
===========

Earlier audits (pre-Wave-F) have duration_ms = NULL for every
stage. Those runs are reported with 'timing data not available'
for the per-stage section but contribute normally to gate-firing
and confidence-histogram aggregations.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from cortex_audit.reader import AuditReader, AuditRow

REPO_ROOT = Path(__file__).resolve().parents[4]
AUDIT_SCHEMA = (REPO_ROOT
                / "packages/audit/src/cortex_audit/schema/audit.sql")


# ─── Stage timings ────────────────────────────────────────────────


@dataclass
class StageTiming:
    stage: str
    count: int
    p50_ms: int
    p95_ms: int
    p99_ms: int
    max_ms: int
    has_timing_data: bool  # False if all duration_ms were NULL


def compute_stage_timings(rows: list[AuditRow]) -> list[StageTiming]:
    """Aggregate duration_ms per stage. Stages with all-NULL durations
    return has_timing_data=False so the report can flag them."""
    by_stage: dict[str, list[int]] = defaultdict(list)
    by_stage_count: dict[str, int] = defaultdict(int)
    for r in rows:
        by_stage_count[r.stage] += 1
        if r.duration_ms is not None:
            by_stage[r.stage].append(r.duration_ms)

    out: list[StageTiming] = []
    # Sort stages by total count descending — busier stages first
    for stage in sorted(by_stage_count.keys(),
                        key=lambda s: -by_stage_count[s]):
        durations = by_stage[stage]
        if durations:
            out.append(StageTiming(
                stage=stage, count=by_stage_count[stage],
                p50_ms=_percentile(durations, 50),
                p95_ms=_percentile(durations, 95),
                p99_ms=_percentile(durations, 99),
                max_ms=max(durations),
                has_timing_data=True,
            ))
        else:
            out.append(StageTiming(
                stage=stage, count=by_stage_count[stage],
                p50_ms=0, p95_ms=0, p99_ms=0, max_ms=0,
                has_timing_data=False,
            ))
    return out


def _percentile(values: list[int], q: float) -> int:
    if not values:
        return 0
    s = sorted(values)
    idx = max(0, min(len(s) - 1, int(round(q / 100.0 * (len(s) - 1)))))
    return s[idx]


# ─── Gate firing rates ────────────────────────────────────────────


# Order matters: scope_mismatch and stage_timeout are observable
# directly; the rest are derived from downgrade_reasons text. We
# prefer the direct observation when both are available.
GATE_NAMES = (
    "scope_mismatch", "stage_timeout",
    "unresolved_terms", "no_evidence", "contradictions",
    "capability_mismatch", "low_confidence", "decisive",
)


def _classify_run(run_rows: list[AuditRow]) -> str:
    """Decide which gate (if any) terminated this run.

    Strategy:
      1. If a 'scope_mismatch' or 'stage_timeout' row exists,
         return that directly.
      2. Otherwise read the final calibrate IR's per_product
         downgrade_reasons and run the same pattern-match as
         eval/runner.py:_infer_reason.
      3. If the verdict is decisive, return 'decisive'.
    """
    stages = {r.stage for r in run_rows}
    if "scope_mismatch" in stages:
        return "scope_mismatch"
    if "stage_timeout" in stages:
        return "stage_timeout"
    # Find the analysis_result row to read the final verdict.
    for r in reversed(run_rows):
        if r.stage == "analysis_result":
            ir = r.ir()
            if ir.get("overall_support_kind") != "inconclusive":
                return "decisive"
            # Aggregate downgrade reasons across per_product.
            joined = " ".join(
                " ".join(p.get("downgrade_reasons", []))
                for p in ir.get("per_product", [])
            ).lower()
            if "unresolved" in joined:
                return "unresolved_terms"
            if ("evidence is about" in joined
                    or "capability_mismatch" in joined
                    or "no shared content tokens" in joined):
                return "capability_mismatch"
            if "contradict" in joined:
                return "contradictions"
            if "no chunks" in joined or "no evidence" in joined:
                return "no_evidence"
            return "low_confidence"
    return "low_confidence"


def compute_gate_rates(
    runs: list[list[AuditRow]],
) -> dict[str, tuple[int, float]]:
    """Per-gate count + share of runs."""
    counts: dict[str, int] = defaultdict(int)
    for run in runs:
        counts[_classify_run(run)] += 1
    total = max(sum(counts.values()), 1)
    return {g: (counts[g], counts[g] / total) for g in GATE_NAMES}


# ─── Scope-hint hit rate ──────────────────────────────────────────


# The full ontology is 5 products at last count; a run with
# product_scope of fewer than this size means narrowing fired.
# We read the actual ontology size at startup to stay correct as
# the ontology evolves.


def _full_ontology_size() -> int:
    from cortex_intake._ontology import known_products
    return len(known_products())


def compute_scope_hint_rate(
    runs: list[list[AuditRow]],
) -> tuple[int, int, float]:
    """Returns (narrowed_count, total_runs, fraction_narrowed).

    'Narrowed' means run_meta.product_scope was strictly smaller
    than the full ontology. This is an upper bound on scope-hint
    firings — it doesn't distinguish (a) requirement-text inference
    from (b) local-context scope hint. Joining against the BatchStore
    is required to make that distinction; the README explains.
    """
    full_size = _full_ontology_size()
    narrowed = 0
    total = 0
    for run in runs:
        for r in run:
            if r.stage == "run_meta":
                ir = r.ir()
                scope = ir.get("product_scope") or []
                total += 1
                if len(scope) < full_size:
                    narrowed += 1
                break
    if total == 0:
        return 0, 0, 0.0
    return narrowed, total, narrowed / total


# ─── Confidence histogram ─────────────────────────────────────────


def compute_confidence_histogram(
    runs: list[list[AuditRow]], n_buckets: int = 10,
) -> tuple[list[tuple[float, float, int]], int, int]:
    """Returns ((lo, hi, count) per bucket, decisive_count, inconclusive_count).

    Only counts decisive verdicts in the histogram; inconclusive
    verdicts have confidence 0 by convention and would skew the
    [0,0.1) bucket. Decisive/inconclusive counts are reported
    separately."""
    buckets: list[int] = [0] * n_buckets
    decisive = 0
    inconclusive = 0
    for run in runs:
        for r in reversed(run):
            if r.stage == "analysis_result":
                ir = r.ir()
                kind = ir.get("overall_support_kind", "inconclusive")
                conf = float(ir.get("overall_confidence", 0.0))
                if kind == "inconclusive":
                    inconclusive += 1
                else:
                    decisive += 1
                    idx = min(int(conf * n_buckets), n_buckets - 1)
                    buckets[idx] += 1
                break
    width = 1.0 / n_buckets
    return (
        [(i * width, (i + 1) * width, buckets[i])
         for i in range(n_buckets)],
        decisive, inconclusive,
    )


# ─── Report rendering ─────────────────────────────────────────────


def render_text_report(audit_path: Path, since_iso: str | None) -> str:
    reader = AuditReader.open(audit_path, AUDIT_SCHEMA)
    run_ids = list(reader.iter_run_ids(since_iso=since_iso))
    runs: list[list[AuditRow]] = [reader.get_run(rid) for rid in run_ids]
    all_rows = [r for run in runs for r in run]

    lines: list[str] = []
    lines.append(f"cortex stats — {audit_path}")
    lines.append(f"  {len(run_ids)} runs"
                 + (f", since {since_iso}" if since_iso else ""))
    lines.append("")

    # 1. Per-stage timings
    lines.append("Per-stage timings (ms)")
    lines.append("  " + "─" * 60)
    timings = compute_stage_timings(all_rows)
    lines.append(f"  {'stage':<22} {'count':>6}  {'p50':>5} {'p95':>5} "
                 f"{'p99':>5} {'max':>5}")
    for t in timings:
        if t.has_timing_data:
            lines.append(f"  {t.stage:<22} {t.count:>6}  "
                         f"{t.p50_ms:>5} {t.p95_ms:>5} "
                         f"{t.p99_ms:>5} {t.max_ms:>5}")
        else:
            lines.append(f"  {t.stage:<22} {t.count:>6}  "
                         f"(no timing data — pre-instrumentation rows)")
    lines.append("")

    # 2. Gate firing rates
    lines.append("Gate firing rates (which stopped each run)")
    lines.append("  " + "─" * 60)
    gates = compute_gate_rates(runs)
    total = sum(c for c, _ in gates.values())
    lines.append(f"  {'gate':<22} {'count':>6}  {'share':>6}")
    for g in GATE_NAMES:
        c, frac = gates[g]
        lines.append(f"  {g:<22} {c:>6}  {frac*100:>5.1f}%")
    lines.append(f"  {'(total)':<22} {total:>6}")
    lines.append("")

    # 3. Scope-hint hit rate
    lines.append("Scope-hint hit rate")
    lines.append("  " + "─" * 60)
    narrowed, total_runs, frac = compute_scope_hint_rate(runs)
    lines.append(
        f"  {narrowed} of {total_runs} runs had narrowed product_scope "
        f"({frac*100:.1f}%)"
    )
    lines.append("  Note: upper bound — includes both requirement-text "
                 "inference and")
    lines.append("        local-context scope hint. Distinguishing the two "
                 "requires")
    lines.append("        joining against the BatchStore for BATCH-mode runs.")
    lines.append("")

    # 4. Confidence histogram
    lines.append("Confidence distribution (decisive verdicts only)")
    lines.append("  " + "─" * 60)
    hist, decisive, inconclusive = compute_confidence_histogram(runs)
    lines.append(f"  decisive: {decisive}   inconclusive: {inconclusive}")
    lines.append(f"  {'bucket':<14} {'count':>6}  bar")
    max_count = max((c for _, _, c in hist), default=1) or 1
    for lo, hi, c in hist:
        bar_len = int(c / max_count * 30)
        lines.append(f"  [{lo:.2f}-{hi:.2f})  {c:>6}  {'█' * bar_len}")
    lines.append("")
    return "\n".join(lines)


def render_json_report(audit_path: Path, since_iso: str | None) -> dict:
    reader = AuditReader.open(audit_path, AUDIT_SCHEMA)
    run_ids = list(reader.iter_run_ids(since_iso=since_iso))
    runs = [reader.get_run(rid) for rid in run_ids]
    all_rows = [r for run in runs for r in run]
    timings = compute_stage_timings(all_rows)
    gates = compute_gate_rates(runs)
    n_scope, n_total, frac = compute_scope_hint_rate(runs)
    hist, decisive, inconclusive = compute_confidence_histogram(runs)
    return {
        "audit_path": str(audit_path),
        "run_count": len(run_ids),
        "since": since_iso,
        "stage_timings": [
            {
                "stage": t.stage, "count": t.count,
                "p50_ms": t.p50_ms, "p95_ms": t.p95_ms,
                "p99_ms": t.p99_ms, "max_ms": t.max_ms,
                "has_timing_data": t.has_timing_data,
            }
            for t in timings
        ],
        "gate_rates": {
            g: {"count": c, "share": frac}
            for g, (c, frac) in gates.items()
        },
        "scope_hint": {
            "narrowed_runs": n_scope, "total_runs": n_total,
            "fraction_narrowed": frac,
        },
        "confidence_histogram": {
            "buckets": [
                {"lo": lo, "hi": hi, "count": c}
                for lo, hi, c in hist
            ],
            "decisive": decisive,
            "inconclusive": inconclusive,
        },
    }


# ─── CLI ───────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cortex_audit.stats",
        description="Operator stats over an audit.sqlite",
    )
    parser.add_argument("audit_path", type=Path,
                        help="Path to audit.sqlite")
    parser.add_argument("--since", default=None,
                        help="ISO timestamp; only include runs newer than this")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)

    if not args.audit_path.exists():
        print(f"audit not found: {args.audit_path}", file=sys.stderr)
        return 1
    if args.format == "json":
        print(json.dumps(
            render_json_report(args.audit_path, args.since),
            indent=2,
        ))
    else:
        print(render_text_report(args.audit_path, args.since))
    return 0


if __name__ == "__main__":
    sys.exit(main())
