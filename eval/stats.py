"""Wave F item 2: operator stats CLI.

Reads an audit.sqlite (and optionally a paired BATCH batch.sqlite) and
reports:

  - stage-latency: counts and percentiles per pipeline stage
  - gates:         which gate stopped each inconclusive run; breakdown
  - scope-hints:   BATCH-only — how often local_context_scope was
                   used vs. default fallback (vs. text-level inference)
  - confidence:    histogram of overall verdict confidence

This is the OPERATOR surface, distinct from the EVAL surface (eval/runner.py).
The eval surface answers "is the model correct on a curated set"; the
stats surface answers "is the model healthy on the last N runs in the
field."

Usage
=====

    python -m eval.stats stage-latency audit.sqlite
    python -m eval.stats gates audit.sqlite
    python -m eval.stats scope-hints audit.sqlite --batch-store batch.sqlite
    python -m eval.stats confidence audit.sqlite
    python -m eval.stats all audit.sqlite [--batch-store batch.sqlite]

Design notes
============

No schema changes. All metrics are derived from data already written
to audit.sqlite (stage durations, IR JSON) and batch.sqlite (requirement
text, local_context_scope_json).

A "verify run" is a contiguous sequence of audit_log rows sharing one
run_id. Some rows have stage='run_meta' (engine version, input text);
the final row is stage='analysis_result' (the verdict). Stages in
between are the pipeline.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


# ─── Audit access ──────────────────────────────────────────────────


def _open_audit(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise FileNotFoundError(f"audit not found: {path}")
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def _open_batch_store(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise FileNotFoundError(f"batch store not found: {path}")
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


# ─── Stage latency ─────────────────────────────────────────────────


def _percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile. q in [0, 100]."""
    if not values:
        return 0.0
    s = sorted(values)
    idx = max(0, min(len(s) - 1, int(round(q / 100.0 * (len(s) - 1)))))
    return s[idx]


def stage_latency(conn: sqlite3.Connection) -> str:
    """Per-stage count + p50/p95/p99/max in milliseconds."""
    rows = conn.execute(
        "SELECT stage, duration_ms FROM audit_log "
        "WHERE duration_ms IS NOT NULL"
    ).fetchall()
    if not rows:
        return "No stage timings recorded in this audit.\n"
    by_stage: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by_stage[r["stage"]].append(float(r["duration_ms"]))

    # Order: pipeline order first, then alphabetical for any unknown.
    canonical_order = [
        "run_meta", "parse", "extract", "normalize",
        "scope_mismatch", "query", "retrieve", "rerank",
        "extract_evidence", "rule_validate", "contradiction_scan",
        "stage_timeout", "calibrate", "analysis_result",
    ]
    ordered = (
        [s for s in canonical_order if s in by_stage]
        + sorted(s for s in by_stage if s not in canonical_order)
    )

    lines = [
        "Stage latency (ms):",
        f"  {'stage':<22} {'count':>6} {'p50':>7} {'p95':>7} "
        f"{'p99':>7} {'max':>7}",
        f"  {'─' * 22} {'─' * 6} {'─' * 7} {'─' * 7} {'─' * 7} {'─' * 7}",
    ]
    for s in ordered:
        ds = by_stage[s]
        lines.append(
            f"  {s:<22} {len(ds):>6} "
            f"{_percentile(ds, 50):>7.1f} {_percentile(ds, 95):>7.1f} "
            f"{_percentile(ds, 99):>7.1f} {max(ds):>7.1f}"
        )
    return "\n".join(lines) + "\n"


# ─── Gate firings ──────────────────────────────────────────────────


@dataclass(frozen=True)
class _GateBreakdown:
    total_runs: int
    decisive: int
    inconclusive: int
    by_gate: dict[str, int]


# Gate identification rules. Each rule maps a phrase pattern (lowercase
# substring) to a gate name. The first matching rule wins.
_GATE_RULES: list[tuple[str, str]] = [
    ("scope_mismatch", "scope_mismatch"),
    ("not in requested scope", "scope_mismatch"),
    ("capability_mismatch", "capability_mismatch"),
    ("evidence is about", "capability_mismatch"),
    ("no shared content tokens", "capability_mismatch"),
    ("unresolved", "unresolved_terms"),
    ("contradict", "contradictions"),
    ("no chunks", "no_evidence"),
    ("no evidence", "no_evidence"),
    ("timeout", "stage_timeout"),
    ("below threshold", "low_confidence"),
    ("low_confidence", "low_confidence"),
    ("no support-hint", "low_confidence"),
]


def _classify_gate(downgrade_reasons: list[str]) -> str | None:
    joined = " ".join(downgrade_reasons).lower()
    for phrase, gate in _GATE_RULES:
        if phrase in joined:
            return gate
    return None


def gates(conn: sqlite3.Connection) -> str:
    """For every run, classify the verdict and (if inconclusive)
    identify which gate stopped it."""
    rows = conn.execute(
        "SELECT run_id, stage, ir_json FROM audit_log "
        "WHERE stage IN ('calibrate', 'analysis_result') "
        "ORDER BY run_id, id"
    ).fetchall()

    by_run: dict[str, dict] = {}
    for r in rows:
        rid = r["run_id"]
        ir = json.loads(r["ir_json"])
        if r["stage"] == "calibrate":
            # Pick the most recent calibrate row per run (last wins).
            by_run.setdefault(rid, {})["calibrate"] = ir
        else:
            by_run.setdefault(rid, {})["analysis"] = ir

    total = len(by_run)
    decisive = 0
    inconclusive = 0
    by_gate: Counter[str] = Counter()
    unclassified: list[str] = []

    for rid, payload in by_run.items():
        cal = payload.get("calibrate") or {}
        kind = cal.get("overall_support_kind")
        if kind == "inconclusive":
            inconclusive += 1
            pp = cal.get("per_product") or []
            # Use the first product's downgrade_reasons (or any).
            reasons: list[str] = []
            for p in pp:
                reasons.extend(p.get("downgrade_reasons") or [])
            gate = _classify_gate(reasons) or "(unclassified)"
            by_gate[gate] += 1
            if gate == "(unclassified)" and len(unclassified) < 5:
                unclassified.append(f"  {rid[:14]}: {reasons!r}")
        elif kind is not None:
            decisive += 1

    lines = [
        f"Gate firings across {total} runs:",
        f"  decisive:       {decisive:>5}  ({100 * decisive / max(total, 1):.1f}%)",
        f"  inconclusive:   {inconclusive:>5}  ({100 * inconclusive / max(total, 1):.1f}%)",
        "",
        f"  Of {inconclusive} inconclusive runs, by gate:",
    ]
    if not by_gate:
        lines.append("    (none)")
    for gate, n in by_gate.most_common():
        pct = 100 * n / max(inconclusive, 1)
        lines.append(f"    {gate:<22} {n:>5}  ({pct:.1f}%)")
    if unclassified:
        lines.append("")
        lines.append("  Unclassified samples (review the rule list):")
        lines.extend(unclassified)
    return "\n".join(lines) + "\n"


# ─── Confidence distribution ───────────────────────────────────────


def confidence_distribution(conn: sqlite3.Connection) -> str:
    """10-bucket histogram of overall_confidence across decisive runs."""
    rows = conn.execute(
        "SELECT ir_json FROM audit_log WHERE stage = 'calibrate'"
    ).fetchall()
    confs: list[float] = []
    for r in rows:
        ir = json.loads(r["ir_json"])
        kind = ir.get("overall_support_kind")
        conf = ir.get("overall_confidence")
        if kind and kind != "inconclusive" and conf is not None:
            confs.append(float(conf))

    if not confs:
        return "No decisive verdicts in this audit.\n"

    buckets = [0] * 10
    for c in confs:
        b = min(9, int(c * 10))
        buckets[b] += 1
    peak = max(buckets) or 1
    bar_width = 24
    lines = [
        f"Overall-confidence distribution ({len(confs)} decisive verdicts):",
        f"  {'bucket':<14} {'count':>6}  histogram",
    ]
    for i, n in enumerate(buckets):
        lo = i / 10.0
        hi = (i + 1) / 10.0
        bar = "█" * int(bar_width * n / peak) if n else ""
        lines.append(f"  [{lo:.2f}-{hi:.2f})    {n:>6}  {bar}")
    lines.append("")
    lines.append(f"  mean: {sum(confs) / len(confs):.3f}   "
                 f"p50: {_percentile(confs, 50):.3f}   "
                 f"p95: {_percentile(confs, 95):.3f}")
    return "\n".join(lines) + "\n"


# ─── Scope-hint hit rate (BATCH) ───────────────────────────────────


def scope_hints(
    audit: sqlite3.Connection, batch_store: sqlite3.Connection,
) -> str:
    """Reconstruct, per requirement in the BATCH store, which scope
    source would have been used by the BATCH runner.

    Priority (mirrors run_batch logic):
      1. requirement_text — text mentions a product directly
      2. local_context — section/context analysis picked one
      3. default_fallback — neither produced a hint
    """
    from cortex_intake.batch import infer_product_scope

    rows = batch_store.execute(
        "SELECT text, local_context_scope_json FROM requirements "
        "WHERE classification = 'technical' AND user_excluded = 0"
    ).fetchall()

    if not rows:
        return ("No technical requirements found in this batch store.\n"
                "Cannot compute scope-hint hit rate.\n")

    text_scope = 0
    local_scope = 0
    default_fb = 0
    for r in rows:
        if infer_product_scope(r["text"], default=[]):
            text_scope += 1
        elif json.loads(r["local_context_scope_json"] or "[]"):
            local_scope += 1
        else:
            default_fb += 1

    total = len(rows)
    return (
        "Scope-hint hit rate (BATCH technical requirements):\n"
        f"  total non-excluded technical requirements: {total}\n"
        f"  scope from requirement text:    {text_scope:>5}  "
        f"({100 * text_scope / total:.1f}%)\n"
        f"  scope from local context hint:  {local_scope:>5}  "
        f"({100 * local_scope / total:.1f}%)\n"
        f"  scope fell back to default:     {default_fb:>5}  "
        f"({100 * default_fb / total:.1f}%)\n"
        f"\n  Wave E item 1 hit rate (local-context saved fallback): "
        f"{100 * local_scope / total:.1f}%\n"
    )


# ─── CLI ───────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Operator stats over an audit.sqlite",
    )
    parser.add_argument(
        "command",
        choices=["stage-latency", "gates", "scope-hints",
                 "confidence", "all"],
        help="Which report to produce.",
    )
    parser.add_argument("audit_db", type=Path)
    parser.add_argument("--batch-store", type=Path, default=None,
                        help="Path to batch.sqlite (required for scope-hints).")
    args = parser.parse_args(argv)

    audit = _open_audit(args.audit_db)
    sections: list[str] = []

    if args.command in ("stage-latency", "all"):
        sections.append(stage_latency(audit))
    if args.command in ("gates", "all"):
        sections.append(gates(audit))
    if args.command in ("confidence", "all"):
        sections.append(confidence_distribution(audit))
    if args.command in ("scope-hints", "all"):
        if args.batch_store is None:
            if args.command == "scope-hints":
                print("error: --batch-store is required for scope-hints",
                      file=sys.stderr)
                return 2
            # 'all' without batch-store: skip scope-hints with a note.
            sections.append("Scope-hint stats: (skipped — pass "
                            "--batch-store to enable)\n")
        else:
            with _open_batch_store(args.batch_store) as bs:
                sections.append(scope_hints(audit, bs))

    print("\n".join(sections))
    return 0


if __name__ == "__main__":
    sys.exit(main())
