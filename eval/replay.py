"""Wave C: replay invariants.

Re-run a past audit row through the *current* engine and compare the
result against the persisted verdict. This protects against silent
regressions when extractors, calibration, or any pipeline stage
changes.

Stability semantics
===================

A replay is STABLE iff:
  - predicted support_kind matches the persisted overall_support_kind
  - inconclusive_reason matches (when both are inconclusive)
  - confidence diff is within `tolerance` (default 0.10)

A replay shows EXPECTED DRIFT iff:
  - the past run's engine_version differs from the current engine_version
  - AND the differences are bounded (e.g., support_kind agrees, only
    confidence changed within `drift_tolerance` — default 0.25)

A replay is a REGRESSION iff:
  - engine_version is the SAME but the verdict differs
  - OR engine_version changed and the differences exceed drift_tolerance

This module is the test-time mechanism for Wave C invariant
"every IR carries a version and any drift is intentional."
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import tempfile
from pathlib import Path
from typing import Literal

# Bootstrap path.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from cortex_audit.reader import AuditReader  # noqa: E402
from cortex_corpus.aliases import load_aliases  # noqa: E402
from cortex_corpus.manifest import ManifestStore  # noqa: E402
from cortex_corpus.ontology import load_ontology  # noqa: E402
from cortex_indexstore.inmemory import (  # noqa: E402
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_ir.chunk import Chunk  # noqa: E402
from cortex_ir.documents import DocumentRecord  # noqa: E402
from cortex_ir.types import utcnow  # noqa: E402
from cortex_audit.writer import AuditWriter  # noqa: E402
from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine  # noqa: E402
from cortex_pipeline.versioning_engine import engine_version  # noqa: E402


REPO_ROOT = _REPO_ROOT
ALIASES_YAML = REPO_ROOT / "corpus" / "aliases.yaml"
ONTOLOGY_YAML = REPO_ROOT / "corpus" / "ontology" / "cortex.yaml"
MANIFEST_SQL = REPO_ROOT / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
AUDIT_SQL = REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql"


Status = Literal["stable", "expected_drift", "regression", "skip_no_meta"]


@dataclasses.dataclass(frozen=True)
class ReplayResult:
    run_id: str
    status: Status
    past_engine_version: str | None
    current_engine_version: str
    past_kind: str
    current_kind: str
    past_reason: str | None
    current_reason: str | None
    past_confidence: float | None
    current_confidence: float | None
    notes: tuple[str, ...]


# ─── Read past audit ───────────────────────────────────────────────


def _read_past_run(audit_db: Path, run_id: str) -> dict | None:
    """Pull run_meta + final verdict from a past audit. Returns None if
    the run is missing or pre-dates run_meta (legacy)."""
    reader = AuditReader.open(audit_db, AUDIT_SQL)
    rows = reader.get_run(run_id)
    if not rows:
        return None
    meta_rows = [r for r in rows if r.stage == "run_meta"]
    if not meta_rows:
        # Pre-Wave-C: no run_meta. We can't replay (no input).
        return None
    meta = meta_rows[0].ir()
    # Final calibration is the last 'calibrate' stage.
    cal_rows = [r for r in rows if r.stage == "calibrate"]
    if not cal_rows:
        return None
    cal = cal_rows[-1].ir()
    return {"meta": meta, "calibration": cal}


# ─── Replay one run ────────────────────────────────────────────────


def replay_run(
    audit_db: Path, run_id: str,
    *, tolerance: float = 0.10, drift_tolerance: float = 0.25,
) -> ReplayResult:
    """Replay one past run against the current engine."""
    past = _read_past_run(audit_db, run_id)
    if past is None:
        return ReplayResult(
            run_id=run_id, status="skip_no_meta",
            past_engine_version=None,
            current_engine_version=engine_version(),
            past_kind="", current_kind="",
            past_reason=None, current_reason=None,
            past_confidence=None, current_confidence=None,
            notes=("audit row lacks run_meta — pre-Wave-C run, cannot replay",),
        )

    meta = past["meta"]
    past_cal = past["calibration"]
    past_kind = past_cal.get("overall_support_kind", "")
    past_conf = past_cal.get("overall_confidence")
    past_reason = None
    pp = past_cal.get("per_product") or []
    if pp:
        past_reason = pp[0].get("inconclusive_reason")

    # Replay requires the original CORPUS to be available. In a real
    # production audit, the chunks are content-addressed by chunk_id
    # and still in the manifest. For the unit test we accept the
    # caller having provided a manifest with the same chunks.
    # For this v1 of replay, we simply re-execute the orchestrator
    # with the recorded input_text + scope and let it retrieve from
    # the same manifest. This means replay against an empty manifest
    # would produce inconclusive(no_evidence) — that's a regression
    # signal, which is the right semantics.
    current = _execute_current_engine(audit_db.parent, meta)
    current_kind = current["support_kind"]
    current_conf = current["confidence"]
    current_reason = current["inconclusive_reason"]

    past_engine = meta.get("engine_version") or "unknown"
    cur_engine = engine_version()
    notes: list[str] = []

    if past_kind == current_kind:
        kind_stable = True
    else:
        kind_stable = False
        notes.append(f"support_kind changed: {past_kind} -> {current_kind}")

    if past_kind == "inconclusive" and past_reason != current_reason:
        notes.append(
            f"inconclusive_reason changed: {past_reason} -> {current_reason}"
        )

    conf_delta = abs((past_conf or 0.0) - (current_conf or 0.0))
    if conf_delta > tolerance:
        notes.append(
            f"confidence delta {conf_delta:.3f} > tolerance {tolerance:.2f}"
        )

    # Classification.
    if kind_stable and conf_delta <= tolerance and \
       past_reason == current_reason:
        status: Status = "stable"
    elif past_engine != cur_engine and \
         kind_stable and conf_delta <= drift_tolerance:
        status = "expected_drift"
    elif past_engine != cur_engine and not kind_stable and \
         conf_delta <= drift_tolerance:
        # Verdict flip with new engine: still expected drift, but flag.
        status = "expected_drift"
        notes.append("verdict flipped with new engine_version — review")
    else:
        status = "regression"

    return ReplayResult(
        run_id=run_id, status=status,
        past_engine_version=past_engine,
        current_engine_version=cur_engine,
        past_kind=past_kind, current_kind=current_kind,
        past_reason=past_reason, current_reason=current_reason,
        past_confidence=past_conf, current_confidence=current_conf,
        notes=tuple(notes),
    )


def _execute_current_engine(audit_db_parent: Path, meta: dict) -> dict:
    """Run the current engine against the same input / scope. Reuses
    the manifest that was attached to the original run."""
    manifest_path = audit_db_parent / "manifest.sqlite"
    if not manifest_path.exists():
        # Manifest gone — every retrieval misses, expected outcome is
        # inconclusive(no_evidence). This itself is a regression signal.
        return {"support_kind": "inconclusive",
                "confidence": 0.0,
                "inconclusive_reason": "no_evidence"}

    # New scratch audit so we don't corrupt the original.
    with tempfile.TemporaryDirectory() as td:
        scratch = Path(td) / "replay_audit.sqlite"
        audit = AuditWriter.open(scratch, AUDIT_SQL)
        manifest = ManifestStore.open(manifest_path, MANIFEST_SQL)
        # Reuse the in-memory index built from the manifest.
        chunks = list(manifest.iter_chunks())
        idx = InMemoryIndex()
        if chunks:
            idx.index(chunks)
        engine = VerifyEngine(
            ontology=load_ontology(ONTOLOGY_YAML),
            aliases=load_aliases(ALIASES_YAML),
            dense=InMemoryDense(idx=idx),
            lexical=InMemoryLexical(idx=idx),
            reranker=KeywordReranker(),
            manifest=manifest, audit=audit,
            config=VerifyConfig(),
        )
        out = engine.verify(
            input_text=meta["input_text"],
            language=meta["language"],
            product_scope=meta["product_scope"],
        )
        scope = meta["product_scope"]
        pp = out.result.per_product
        if len(scope) == 1:
            target = next((p for p in pp if p.product_id == scope[0]), None)
        else:
            target = None
        if target is not None:
            reason = None
            if target.support_kind == "inconclusive" and target.downgrade_reasons:
                reason = _infer_reason(target.downgrade_reasons)
            return {
                "support_kind": target.support_kind,
                "confidence": target.confidence,
                "inconclusive_reason": reason,
            }
        return {
            "support_kind": out.result.overall_support_kind,
            "confidence": out.result.overall_confidence,
            "inconclusive_reason": None,
        }


def _infer_reason(reasons: list[str]) -> str | None:
    joined = " ".join(reasons).lower()
    if "scope_mismatch" in joined or "not in requested scope" in joined:
        return "scope_mismatch"
    if "unresolved" in joined:
        return "unresolved_terms"
    if "contradict" in joined:
        return "contradictions"
    if "no chunks" in joined or "no evidence" in joined:
        return "no_evidence"
    if "below threshold" in joined or "low_confidence" in joined \
       or "no support-hint" in joined:
        return "low_confidence"
    return None


# ─── Bulk replay ───────────────────────────────────────────────────


def replay_all(audit_db: Path, *, limit: int | None = None) -> list[ReplayResult]:
    reader = AuditReader.open(audit_db, AUDIT_SQL)
    out: list[ReplayResult] = []
    for i, run_id in enumerate(reader.iter_run_ids()):
        if limit is not None and i >= limit:
            break
        out.append(replay_run(audit_db, run_id))
    return out


def format_results(results: list[ReplayResult]) -> str:
    lines: list[str] = []
    counts = {"stable": 0, "expected_drift": 0, "regression": 0,
              "skip_no_meta": 0}
    for r in results:
        counts[r.status] += 1
        sym = {"stable": "OK", "expected_drift": "DRIFT",
               "regression": "REGRESSION", "skip_no_meta": "SKIP"}[r.status]
        lines.append(
            f"  [{sym:<10}] {r.run_id[:14]}  "
            f"{r.past_kind} -> {r.current_kind}  "
            f"({r.past_engine_version} -> {r.current_engine_version})"
        )
        for n in r.notes:
            lines.append(f"             • {n}")
    lines.append("")
    lines.append(f"  Total: {len(results)}  "
                 f"stable={counts['stable']}  "
                 f"drift={counts['expected_drift']}  "
                 f"regression={counts['regression']}  "
                 f"skip={counts['skip_no_meta']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replay past audit runs against the current engine",
    )
    parser.add_argument("audit_db", type=Path, help="Path to audit.sqlite")
    parser.add_argument("--run-id", help="Replay just this run_id")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)

    if args.run_id:
        results = [replay_run(args.audit_db, args.run_id)]
    else:
        results = replay_all(args.audit_db, limit=args.limit)

    print(format_results(results))
    n_regression = sum(1 for r in results if r.status == "regression")
    return 0 if n_regression == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
