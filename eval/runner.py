"""Gold-set runner for the verify pipeline.

For each gold case:
  1. Build a fresh VerifyEngine with an isolated audit + manifest +
     in-memory index populated from the case's inline corpus.
  2. Invoke VerifyEngine.verify with the requirement and product scope.
  3. Judge the result against the case's `expected` assertions.

Outputs:
  - Per-case PASS / FAIL with reason
  - Confusion matrix on support_kind (predicted vs expected)
  - Reliability diagram (confidence calibration: bucket cases by
    predicted confidence, report accuracy per bucket)
  - Optional CSV dump for downstream plotting

Determinism notes:
  - chunk.created_at = now() - timedelta(days=spec.age_days)
    so recency_score is stable across runs (both timestamps move
    forward at the same rate).
  - Case files are loaded in sorted-by-case_id order.

Exit codes:
  0 — all cases passed
  1 — at least one case failed
  2 — runner-level error (bad YAML, schema violation, etc.)

This module is intended to be imported (programmatic API) and
invoked from CLI (`python -m eval.runner` or
`eval/runners/run_gold.py`).
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import sys
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Iterable

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import load_ontology
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow
from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

from eval.case_schema import GoldCase, load_cases

# Paths anchored relative to this file: parents[1] = repo root.
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GOLD_DIR = REPO_ROOT / "eval" / "gold" / "verify"
DEFAULT_REPORTS_DIR = REPO_ROOT / "eval" / "reports"
ALIASES_YAML = REPO_ROOT / "corpus" / "aliases.yaml"
ONTOLOGY_YAML = REPO_ROOT / "corpus" / "ontology" / "cortex.yaml"
MANIFEST_SQL = REPO_ROOT / "packages" / "corpus" / "src" / "cortex_corpus" / "schema" / "manifest.sql"
AUDIT_SQL = REPO_ROOT / "packages" / "audit" / "src" / "cortex_audit" / "schema" / "audit.sql"


# ─── Result types ──────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class CaseResult:
    case_id: str
    language: str
    expected_kind: str
    expected_reason: str | None
    predicted_kind: str
    predicted_reason: str | None
    confidence: float
    passed: bool
    failures: tuple[str, ...]
    citations_publication_ids: tuple[str, ...]
    latency_ms: float = 0.0
    """Wall-clock duration of run_case in milliseconds (build_engine
    + verify), measured by the runner. Used for p50/p95/p99 reporting."""


@dataclasses.dataclass(frozen=True)
class Report:
    results: list[CaseResult]
    confusion: dict[tuple[str, str], int]  # (expected, predicted) -> count
    calibration: list[tuple[float, float, int, float]]  # lo, hi, count, accuracy
    per_class: dict[str, tuple[float, float]]  # kind -> (precision, recall)
    pass_count: int
    fail_count: int
    ece_decisive: float
    """ECE computed over decisive predictions only (excludes inconclusive)."""
    latency_p50_ms: float
    latency_p95_ms: float
    latency_p99_ms: float
    latency_max_ms: float

    @property
    def pass_rate(self) -> float:
        n = self.pass_count + self.fail_count
        return self.pass_count / n if n else 1.0


# ─── Engine construction (one per case) ────────────────────────────


def _build_engine(case: GoldCase, tmp_dir: Path) -> VerifyEngine:
    """Build an isolated VerifyEngine for one gold case.

    Each case gets its own temp dir for audit + manifest SQLite files
    and its own in-memory index, so cases cannot leak state into one
    another.
    """
    manifest = ManifestStore.open(tmp_dir / "manifest.sqlite", MANIFEST_SQL)
    audit = AuditWriter.open(tmp_dir / "audit.sqlite", AUDIT_SQL)

    # One DocumentRecord per unique publication_id.
    seen_pubs: set[str] = set()
    for spec in case.corpus:
        if spec.publication_id in seen_pubs:
            continue
        seen_pubs.add(spec.publication_id)
        manifest.upsert_document(DocumentRecord(
            publication_id=spec.publication_id,
            product_id=spec.product_id,
            title=f"{spec.product_id.upper()} – {spec.publication_id}",
            source_url=f"https://docs-cortex.paloaltonetworks.com/r/{spec.publication_id}",
            local_path=f"{spec.product_id}/{spec.publication_id}.html",
            state="indexed",
            last_synced_at=utcnow(),
        ))

    chunks: list[Chunk] = []
    now = utcnow()
    for i, spec in enumerate(case.corpus):
        text = spec.text
        created = now - timedelta(days=spec.age_days)
        chunks.append(Chunk(
            chunk_id=Chunk.compute_id(
                publication_id=spec.publication_id,
                topic_id=spec.topic_id,
                char_offset_start=i * 1000,
                char_offset_end=i * 1000 + len(text),
                text=text,
            ),
            publication_id=spec.publication_id,
            topic_id=spec.topic_id,
            product_id=spec.product_id,
            source_url=f"https://docs-cortex.paloaltonetworks.com/r/{spec.publication_id}",
            language=case.language,  # type: ignore[arg-type]
            text=text,
            char_offset_start=i * 1000,
            char_offset_end=i * 1000 + len(text),
            content_sha256=Chunk.compute_content_sha(text),
            created_at=created,
            breadcrumb=list(spec.breadcrumb),
        ))
    if chunks:
        manifest.upsert_chunks(chunks)
    idx = InMemoryIndex()
    if chunks:
        idx.index(chunks)

    return VerifyEngine(
        ontology=load_ontology(ONTOLOGY_YAML),
        aliases=load_aliases(ALIASES_YAML),
        dense=InMemoryDense(idx=idx),
        lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(),
        manifest=manifest,
        audit=audit,
        # Use production defaults — that's what we're tuning toward.
        config=VerifyConfig(),
    )


# ─── Judging ───────────────────────────────────────────────────────


def _judge(case: GoldCase, predicted_kind: str, predicted_reason: str | None,
           confidence: float, requires_dc_review: bool,
           citation_publications: list[str]) -> tuple[bool, list[str]]:
    """Compare predicted against expected. Returns (passed, list of failures)."""
    e = case.expected
    failures: list[str] = []

    if predicted_kind != e.support_kind:
        failures.append(
            f"support_kind: expected {e.support_kind}, got {predicted_kind}"
        )

    if e.support_kind == "inconclusive":
        if predicted_reason != e.inconclusive_reason:
            failures.append(
                f"inconclusive_reason: expected {e.inconclusive_reason}, "
                f"got {predicted_reason}"
            )

    if not (e.confidence_min <= confidence <= e.confidence_max):
        failures.append(
            f"confidence: expected [{e.confidence_min:.2f}, {e.confidence_max:.2f}], "
            f"got {confidence:.4f}"
        )

    if e.allowed_citation_publications:
        allowed = set(e.allowed_citation_publications)
        unexpected = [p for p in citation_publications if p not in allowed]
        if unexpected:
            failures.append(
                f"unexpected citations from outside allowlist: {unexpected!r}"
            )

    if e.required_citation_publications:
        required = set(e.required_citation_publications)
        actually = set(citation_publications)
        missing = required - actually
        if missing:
            failures.append(
                f"missing required citations: {sorted(missing)!r}"
            )

    if len(citation_publications) < e.min_citation_count:
        failures.append(
            f"citation count: expected ≥ {e.min_citation_count}, "
            f"got {len(citation_publications)}"
        )

    if e.require_dc_review is not None and requires_dc_review != e.require_dc_review:
        failures.append(
            f"requires_dc_review: expected {e.require_dc_review}, "
            f"got {requires_dc_review}"
        )

    return (not failures, failures)


# ─── Case execution ────────────────────────────────────────────────


def run_case(case: GoldCase, tmp_dir: Path) -> CaseResult:
    import time
    t0 = time.perf_counter()
    engine = _build_engine(case, tmp_dir)
    out = engine.verify(
        input_text=case.requirement,
        language=case.language,  # type: ignore[arg-type]
        product_scope=case.product_scope,
    )
    latency_ms = (time.perf_counter() - t0) * 1000.0
    # Pick the verdict for the (sole) product in scope; multi-product
    # scopes use the overall verdict.
    scope = case.product_scope
    if len(scope) == 1:
        per = next(
            (p for p in out.result.per_product if p.product_id == scope[0]),
            None,
        )
        if per is None:
            # Fallback to overall.
            predicted_kind = out.result.overall_support_kind
            predicted_reason = None
            confidence = out.result.overall_confidence
            citations_pub_ids: list[str] = []
        else:
            predicted_kind = per.support_kind
            predicted_reason = (
                per.downgrade_reasons[0].split(":")[0]
                if predicted_kind == "inconclusive" and per.downgrade_reasons
                else None
            )
            # The reason string isn't easily reverse-mappable from
            # PerProductVerdict.downgrade_reasons; pull it from the
            # underlying VerdictReasoning via the calibrate output…
            # Instead, scan downgrade_reasons against the known set.
            predicted_reason = _infer_reason(per.downgrade_reasons, predicted_kind)
            confidence = per.confidence
            citations_pub_ids = [c.publication_id for c in per.citations]
    else:
        predicted_kind = out.result.overall_support_kind
        predicted_reason = None
        confidence = out.result.overall_confidence
        citations_pub_ids = []

    passed, failures = _judge(
        case, predicted_kind, predicted_reason, confidence,
        out.result.requires_dc_review, citations_pub_ids,
    )
    return CaseResult(
        case_id=case.case_id,
        language=case.language,
        expected_kind=case.expected.support_kind,
        expected_reason=case.expected.inconclusive_reason,
        predicted_kind=predicted_kind,
        predicted_reason=predicted_reason,
        confidence=confidence,
        passed=passed,
        failures=tuple(failures),
        citations_publication_ids=tuple(citations_pub_ids),
        latency_ms=latency_ms,
    )


_KNOWN_REASONS = (
    "no_evidence", "low_confidence", "contradictions",
    "unresolved_terms", "ambiguous_scope", "scope_mismatch",
)


def _infer_reason(reasons: list[str], kind: str) -> str | None:
    """Heuristic: scan downgrade_reasons for the known InconclusiveReason
    tokens. Cheap and exact because PerProductVerdict.downgrade_reasons
    is built from controlled strings in calibrate.py."""
    if kind != "inconclusive":
        return None
    joined = " ".join(reasons).lower()
    if "scope_mismatch" in joined or "not in requested scope" in joined:
        return "scope_mismatch"
    if "capability_mismatch" in joined or \
       "no shared content tokens" in joined or \
       "evidence is about" in joined:
        return "capability_mismatch"
    if "unresolved" in joined:
        return "unresolved_terms"
    if "contradict" in joined:
        return "contradictions"
    if "no chunks" in joined or "no evidence" in joined:
        return "no_evidence"
    if "below threshold" in joined or "low_confidence" in joined:
        return "low_confidence"
    return None


# ─── Metrics ───────────────────────────────────────────────────────


def _confusion(results: Iterable[CaseResult]) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = defaultdict(int)
    for r in results:
        out[(r.expected_kind, r.predicted_kind)] += 1
    return dict(out)


def _per_class_precision_recall(
    results: list[CaseResult],
) -> dict[str, tuple[float, float]]:
    """Per-class precision and recall on support_kind."""
    expected_counter: Counter[str] = Counter(r.expected_kind for r in results)
    predicted_counter: Counter[str] = Counter(r.predicted_kind for r in results)
    tp: Counter[str] = Counter()
    for r in results:
        if r.expected_kind == r.predicted_kind:
            tp[r.expected_kind] += 1
    out: dict[str, tuple[float, float]] = {}
    for kind in sorted(set(expected_counter) | set(predicted_counter)):
        p_total = predicted_counter.get(kind, 0)
        r_total = expected_counter.get(kind, 0)
        precision = tp[kind] / p_total if p_total else 0.0
        recall = tp[kind] / r_total if r_total else 0.0
        out[kind] = (round(precision, 4), round(recall, 4))
    return out


def _calibration_buckets(
    results: list[CaseResult], n_buckets: int = 10,
) -> list[tuple[float, float, int, float]]:
    """Reliability buckets: (lo, hi, count, accuracy)."""
    buckets: list[list[CaseResult]] = [[] for _ in range(n_buckets)]
    for r in results:
        # Clamp to [0, n-1].
        idx = min(int(r.confidence * n_buckets), n_buckets - 1)
        buckets[idx].append(r)
    out: list[tuple[float, float, int, float]] = []
    for i, bucket in enumerate(buckets):
        lo = i / n_buckets
        hi = (i + 1) / n_buckets
        n = len(bucket)
        acc = (
            sum(1 for r in bucket if r.expected_kind == r.predicted_kind) / n
            if n else 0.0
        )
        out.append((lo, hi, n, acc))
    return out


def _expected_calibration_error(
    results: list[CaseResult], n_buckets: int = 10,
    decisive_only: bool = True,
) -> float:
    """Expected Calibration Error.

    ECE = Σ_b (|B_b| / N) · |acc(B_b) - conf(B_b)|

    where buckets are over predicted confidence in [0, 1]. By default we
    compute ECE only over decisive predictions (predicted_kind !=
    'inconclusive'); inconclusive verdicts have confidence = 0 by
    convention, which would dominate the [0.0, 0.1] bucket with cases
    that aren't really 'confidence-of-correctness' predictions.
    """
    contributions = _ece_contributions(results, n_buckets, decisive_only)
    return sum(c[3] for c in contributions)


def _ece_contributions(
    results: list[CaseResult], n_buckets: int = 10,
    decisive_only: bool = True,
) -> list[tuple[float, float, int, float, float, float]]:
    """Per-bucket decomposition of ECE.

    Returns one tuple per non-empty bucket:
        (lo, hi, count, contribution, avg_conf, acc)

    `contribution` is (count / total) * |acc - avg_conf` — these sum
    to ECE. Used by `--probe` to surface WHICH bucket dominates ECE,
    which tells the operator whether to retune (one bucket misaligned)
    or rebalance the probe set (multiple buckets spread the error).
    """
    if decisive_only:
        rs = [r for r in results if r.predicted_kind != "inconclusive"]
    else:
        rs = list(results)
    if not rs:
        return []
    buckets: list[list[CaseResult]] = [[] for _ in range(n_buckets)]
    for r in rs:
        idx = min(int(r.confidence * n_buckets), n_buckets - 1)
        buckets[idx].append(r)
    n_total = len(rs)
    out: list[tuple[float, float, int, float, float, float]] = []
    width = 1.0 / n_buckets
    for i, bucket in enumerate(buckets):
        if not bucket:
            continue
        lo = i * width
        hi = (i + 1) * width
        avg_conf = sum(r.confidence for r in bucket) / len(bucket)
        acc = sum(
            1 for r in bucket if r.expected_kind == r.predicted_kind
        ) / len(bucket)
        contribution = (len(bucket) / n_total) * abs(acc - avg_conf)
        out.append((lo, hi, len(bucket), contribution, avg_conf, acc))
    # Sort by contribution descending so the dominant bucket is first.
    out.sort(key=lambda t: -t[3])
    return out


def _percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile. q in [0,100]."""
    if not values:
        return 0.0
    s = sorted(values)
    idx = max(0, min(len(s) - 1, int(round(q / 100.0 * (len(s) - 1)))))
    return s[idx]


def build_report(results: list[CaseResult]) -> Report:
    pass_count = sum(1 for r in results if r.passed)
    latencies = [r.latency_ms for r in results]
    return Report(
        results=results,
        confusion=_confusion(results),
        calibration=_calibration_buckets(results),
        per_class=_per_class_precision_recall(results),
        pass_count=pass_count,
        fail_count=len(results) - pass_count,
        ece_decisive=_expected_calibration_error(results, decisive_only=True),
        latency_p50_ms=_percentile(latencies, 50),
        latency_p95_ms=_percentile(latencies, 95),
        latency_p99_ms=_percentile(latencies, 99),
        latency_max_ms=max(latencies) if latencies else 0.0,
    )


# ─── Output formatters ─────────────────────────────────────────────


def format_report(report: Report) -> str:
    lines: list[str] = []
    n = len(report.results)
    lines.append("")
    lines.append("=" * 72)
    lines.append("  Gold-set verify report")
    lines.append("=" * 72)
    lines.append("")

    # Per-case
    width = max((len(r.case_id) for r in report.results), default=8)
    for r in report.results:
        mark = "PASS" if r.passed else "FAIL"
        lines.append(
            f"  [{mark}]  {r.case_id:<{width}}  "
            f"expected={r.expected_kind:<13} got={r.predicted_kind:<13} "
            f"conf={r.confidence:.3f}"
        )
        if not r.passed:
            for f in r.failures:
                lines.append(f"           • {f}")

    lines.append("")
    lines.append(f"  Pass: {report.pass_count}/{n}  "
                 f"({100.0 * report.pass_rate:5.1f}%)")
    lines.append("")

    # Confusion matrix
    lines.append("  Confusion matrix (rows=expected, cols=predicted):")
    kinds = sorted(
        {k for k, _ in report.confusion}
        | {k for _, k in report.confusion}
    )
    if kinds:
        col_w = max(13, max(len(k) for k in kinds) + 1)
        header = " " * 14 + "".join(f"{k:>{col_w}}" for k in kinds)
        lines.append("  " + header)
        for exp in kinds:
            row = f"  {exp:<13}"
            for pred in kinds:
                row += f"{report.confusion.get((exp, pred), 0):>{col_w}}"
            lines.append(row)
    lines.append("")

    # Per-class precision/recall
    lines.append("  Per-class precision / recall:")
    lines.append(f"  {'kind':<14}{'precision':>11}{'recall':>10}")
    for kind, (p, r) in report.per_class.items():
        lines.append(f"  {kind:<14}{p:>11.3f}{r:>10.3f}")
    lines.append("")

    # Calibration
    lines.append("  Confidence calibration (reliability diagram):")
    lines.append(f"  {'bucket':<14}{'count':>8}{'accuracy':>11}  bar")
    for lo, hi, count, acc in report.calibration:
        bar = "█" * int(round(acc * 30)) if count else ""
        lines.append(
            f"  [{lo:.2f}-{hi:.2f})    {count:>5}     {acc:>6.3f}    {bar}"
        )
    lines.append("")
    lines.append(f"  Expected Calibration Error (decisive only): {report.ece_decisive:.4f}")
    lines.append("")
    lines.append("  Latency (wall-clock, build_engine + verify):")
    lines.append(f"    p50: {report.latency_p50_ms:>7.1f} ms")
    lines.append(f"    p95: {report.latency_p95_ms:>7.1f} ms")
    lines.append(f"    p99: {report.latency_p99_ms:>7.1f} ms")
    lines.append(f"    max: {report.latency_max_ms:>7.1f} ms")
    lines.append("")
    return "\n".join(lines)


def write_csv(report: Report, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([
            "case_id", "language", "expected_kind", "expected_reason",
            "predicted_kind", "predicted_reason", "confidence",
            "passed", "failures",
        ])
        for r in report.results:
            w.writerow([
                r.case_id, r.language,
                r.expected_kind, r.expected_reason or "",
                r.predicted_kind, r.predicted_reason or "",
                f"{r.confidence:.4f}",
                "1" if r.passed else "0",
                "; ".join(r.failures),
            ])


def write_calibration_csv(report: Report, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["bucket_lo", "bucket_hi", "count", "accuracy"])
        for lo, hi, count, acc in report.calibration:
            w.writerow([f"{lo:.2f}", f"{hi:.2f}", count, f"{acc:.4f}"])


# ─── CLI entry point ───────────────────────────────────────────────


def run(
    gold_dir: Path = DEFAULT_GOLD_DIR,
    reports_dir: Path = DEFAULT_REPORTS_DIR,
    smoke: bool = False,
    verbose: bool = False,
) -> Report:
    """Run the runner programmatically. Returns the Report."""
    import tempfile
    cases = load_cases(gold_dir)
    if smoke:
        # Smoke mode: pick one case per (language, expected_kind) bucket.
        by_bucket: dict[tuple[str, str], GoldCase] = {}
        for c in cases:
            key = (c.language, c.expected.support_kind)
            by_bucket.setdefault(key, c)
        cases = sorted(by_bucket.values(), key=lambda c: c.case_id)
    results: list[CaseResult] = []
    with tempfile.TemporaryDirectory() as td:
        td_root = Path(td)
        for case in cases:
            case_tmp = td_root / case.case_id
            case_tmp.mkdir(parents=True, exist_ok=True)
            try:
                results.append(run_case(case, case_tmp))
            except Exception as exc:  # noqa: BLE001
                results.append(CaseResult(
                    case_id=case.case_id,
                    language=case.language,
                    expected_kind=case.expected.support_kind,
                    expected_reason=case.expected.inconclusive_reason,
                    predicted_kind="ERROR",
                    predicted_reason=None,
                    confidence=0.0,
                    passed=False,
                    failures=(f"runner exception: {exc!r}",),
                    citations_publication_ids=(),
                ))
    report = build_report(results)
    if verbose or report.fail_count > 0:
        print(format_report(report))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the gold-set verify regression",
    )
    parser.add_argument(
        "--gold-dir", type=Path, default=DEFAULT_GOLD_DIR,
        help="Directory containing gold case YAMLs.",
    )
    parser.add_argument(
        "--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR,
        help="Where to write CSV reports.",
    )
    parser.add_argument(
        "--smoke", action="store_true",
        help="Smoke mode: one case per (lang × expected_kind) bucket.",
    )
    parser.add_argument(
        "--no-csv", action="store_true",
        help="Skip CSV output.",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Print full report even on success.",
    )
    parser.add_argument(
        "--probe", action="store_true",
        help=(
            "Probe mode: don't exit non-zero on cases that miss their "
            "expected support_kind. Calibration probes are EXPECTED to "
            "have <100%% accuracy — the point is to measure whether the "
            "model's confidence matches its accuracy (ECE). Use with "
            "--gold-dir eval/gold/probe."
        ),
    )
    args = parser.parse_args(argv)

    try:
        report = run(
            gold_dir=args.gold_dir,
            reports_dir=args.reports_dir,
            smoke=args.smoke,
            verbose=args.verbose,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"runner error: {exc!r}", file=sys.stderr)
        return 2

    print(format_report(report))
    if not args.no_csv:
        # Probe runs go to a separate file so they don't overwrite
        # regression CSVs.
        suffix = "_probe" if args.probe else ""
        per_case_csv = args.reports_dir / f"verify_gold{suffix}.csv"
        calib_csv = args.reports_dir / f"verify_gold_calibration{suffix}.csv"
        write_csv(report, per_case_csv)
        write_calibration_csv(report, calib_csv)
        print(f"\n  wrote {per_case_csv}")
        print(f"  wrote {calib_csv}")

    if args.probe:
        # Probe mode: report ECE prominently + the per-bucket
        # decomposition that tells the operator WHICH bucket dominates.
        contribs = _ece_contributions(report.results, n_buckets=10,
                                       decisive_only=True)
        print(f"\n  PROBE MODE: ECE-decisive = {report.ece_decisive:.4f} "
              f"({'PASS' if report.ece_decisive < 0.10 else 'FAIL'} "
              f"vs target 0.10)")
        if contribs:
            print()
            print("  ECE per-bucket decomposition (sorted by contribution):")
            print(f"  {'bucket':<14} {'n':>3}  {'avg_conf':>9}  "
                  f"{'accuracy':>9}  {'|gap|':>7}  {'contrib':>8}")
            for lo, hi, n, contrib, avg_conf, acc in contribs:
                gap = abs(acc - avg_conf)
                print(f"  [{lo:.2f}-{hi:.2f})  {n:>3}  "
                      f"{avg_conf:>9.3f}  {acc:>9.3f}  "
                      f"{gap:>7.3f}  {contrib:>8.4f}")
            top = contribs[0]
            share = top[3] / max(report.ece_decisive, 1e-9) * 100
            print(f"\n  Dominant bucket: [{top[0]:.2f}-{top[1]:.2f}) "
                  f"contributes {share:.0f}% of total ECE "
                  f"(model says ~{top[4]:.2f}, reality is {top[5]:.2f}).")
        return 0

    return 0 if report.fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
