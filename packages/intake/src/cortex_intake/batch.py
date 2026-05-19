"""BATCH mode runner: drive the VerifyEngine across every technical
requirement in a batch.

Public API
==========

  run_batch(store, batch_id, engine, *, progress=None,
            default_product_scope=None, on_error_continue=True)
      Runs every technical, non-excluded requirement through the
      VerifyEngine. Persists a `BatchVerifyResult` per requirement.
      Returns a `BatchAggregation` snapshot of the results.

  aggregate(results) -> BatchAggregation
      Stand-alone aggregator over a list of `BatchVerifyResult`.
      Same shape as the value `run_batch` returns; useful for re-
      aggregating after the user re-runs or edits.

  infer_product_scope(text, default=None) -> list[str]
      Pick product_ids mentioned in `text` (from the ontology).
      Falls back to `default` (or every product) when none match.

Error isolation
===============

Every requirement runs inside its own try/except. A failure produces a
synthesised `inconclusive(low_confidence)` verdict whose downgrade
reason is the exception message; the batch continues. Without this,
one malformed requirement could abort the whole document.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable



from cortex_intake._ontology import detect_products, known_products
from cortex_intake.persistence import BatchStore, BatchVerifyResult
from cortex_pipeline.orchestrator import VerifyEngine


# ─── Product scope inference ──────────────────────────────────────


def _known_products() -> list[tuple[str, list[str]]]:
    """Compatibility shim for code that still calls the private name."""
    return known_products()


def infer_product_scope(
    text: str, default: list[str] | None = None,
) -> list[str]:
    """Pick product_ids mentioned in `text` (preserving discovery
    order). Falls back to `default` (or [] when None) when no product
    is named."""
    counts = detect_products(text)
    if counts:
        # Preserve ontology order (which `known_products()` defines)
        # rather than dict insertion order — keeps the scope list
        # deterministic across runs.
        return [pid for pid, _ in known_products() if pid in counts]
    return list(default) if default else []


# ─── Aggregation ──────────────────────────────────────────────────


@dataclass(frozen=True)
class BatchAggregation:
    """Snapshot of a batch's verify results.

    Read-only summary the runner returns and CLIs / reports re-use.
    """
    total: int
    by_kind: dict[str, int] = field(default_factory=dict)
    by_inconclusive_reason: dict[str, int] = field(default_factory=dict)
    requires_dc_review_count: int = 0
    avg_confidence_decisive: float = 0.0
    """Mean confidence over decisive (non-inconclusive) verdicts.
    0.0 when the batch has no decisive verdicts."""


def aggregate(results: list[BatchVerifyResult]) -> BatchAggregation:
    """Aggregate a list of verify results."""
    if not results:
        return BatchAggregation(total=0)
    by_kind: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    decisive_confs: list[float] = []
    dc_review = 0
    for r in results:
        by_kind[r.support_kind] = by_kind.get(r.support_kind, 0) + 1
        if r.support_kind == "inconclusive" and r.inconclusive_reason:
            by_reason[r.inconclusive_reason] = (
                by_reason.get(r.inconclusive_reason, 0) + 1
            )
        if r.support_kind != "inconclusive":
            decisive_confs.append(r.confidence)
        if r.requires_dc_review:
            dc_review += 1
    avg_decisive = (
        sum(decisive_confs) / len(decisive_confs)
        if decisive_confs else 0.0
    )
    return BatchAggregation(
        total=len(results),
        by_kind=by_kind,
        by_inconclusive_reason=by_reason,
        requires_dc_review_count=dc_review,
        avg_confidence_decisive=round(avg_decisive, 4),
    )


# ─── Progress callback ────────────────────────────────────────────


ProgressCallback = Callable[[int, int, str], None]
"""Progress callback signature: (current, total, requirement_id) -> None."""


# ─── Runner ───────────────────────────────────────────────────────


def run_batch(
    store: BatchStore, batch_id: str, engine: VerifyEngine,
    *,
    default_product_scope: list[str] | None = None,
    progress: ProgressCallback | None = None,
    on_error_continue: bool = True,
) -> BatchAggregation:
    """Drive the verify engine across every technical, non-excluded
    requirement in `batch_id`. Persists results as it goes.

    Returns a BatchAggregation snapshot. The batch's status is moved
    to `verified` even when zero requirements ran (the run completed
    cleanly with nothing to do).
    """
    batch = store.get_batch(batch_id)
    if batch is None:
        raise ValueError(f"unknown batch_id: {batch_id}")

    reqs = store.list_requirements(
        batch_id, classification="technical", include_excluded=False,
    )

    if default_product_scope is None:
        default_product_scope = [pid for pid, _ in _known_products()]

    results: list[BatchVerifyResult] = []
    total = len(reqs)
    for i, req in enumerate(reqs, start=1):
        # Scope resolution priority (Wave E item 1):
        #   1. products mentioned IN the requirement text itself
        #   2. products inferred from the requirement's local document
        #      context (precomputed at extraction time)
        #   3. default (full ontology, or runner-supplied fallback)
        text_scope = infer_product_scope(req.text, default=[])
        if text_scope:
            scope = text_scope
            scope_source = "requirement_text"
        elif req.local_context_scope:
            scope = list(req.local_context_scope)
            scope_source = "local_context"
        else:
            scope = list(default_product_scope)
            scope_source = "default_fallback"
        try:
            out = engine.verify(
                input_text=req.text,
                language=req.language,  # type: ignore[arg-type]
                product_scope=scope,
            )
            kind = out.result.overall_support_kind
            conf = out.result.overall_confidence
            inc_reason = _infer_reason(out.result.per_product, kind)
            citations = [
                {"publication_id": c.publication_id,
                 "topic_id": c.topic_id,
                 "source_url": str(c.source_url),
                 "excerpt": c.excerpt}
                for pp in out.result.per_product for c in pp.citations
            ]
            result = BatchVerifyResult(
                requirement_id=req.requirement_id,
                batch_id=batch_id,
                run_id=out.result.run_id,
                support_kind=kind,
                confidence=conf,
                inconclusive_reason=inc_reason,
                answer_text=out.answer_text,
                markdown=out.markdown,
                citations=citations,
                requires_dc_review=out.result.requires_dc_review,
                completed_at=datetime.now(timezone.utc),
            )
        except Exception as exc:  # noqa: BLE001
            if not on_error_continue:
                raise
            result = BatchVerifyResult(
                requirement_id=req.requirement_id,
                batch_id=batch_id,
                run_id="run_error_" + req.requirement_id[-8:],
                support_kind="inconclusive",
                confidence=0.0,
                inconclusive_reason="low_confidence",
                answer_text=f"Batch runner caught: {exc!r}",
                markdown="",
                citations=[],
                requires_dc_review=True,
                completed_at=datetime.now(timezone.utc),
            )
        store.save_verify_result(result)
        results.append(result)
        if progress is not None:
            progress(i, total, req.requirement_id)

    store.mark_verified(batch_id)
    return aggregate(results)


def _infer_reason(per_product, top_kind: str) -> str | None:
    if top_kind != "inconclusive":
        return None
    for pp in per_product:
        joined = " ".join(pp.downgrade_reasons or []).lower()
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
        if "below threshold" in joined or "low_confidence" in joined \
                or "no support-hint" in joined or "timeout" in joined:
            return "low_confidence"
    return None


__all__ = [
    "run_batch", "aggregate", "BatchAggregation", "ProgressCallback",
    "infer_product_scope",
]
