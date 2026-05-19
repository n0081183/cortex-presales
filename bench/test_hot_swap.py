"""Tests for the hot-swap benchmark harness.

We don't assert on absolute latency numbers — those vary by machine.
Instead we cover:

  * Synthetic bundle builds correctly and the factory can load it
  * run_benchmark returns the expected report shape
  * CSV and Markdown reports are appended (not clobbered) across runs
  * The gate calculation is correct
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "bench"))

from hot_swap import (  # noqa: E402
    _build_synthetic_bundle, _percentile, _shape_report,
    run_benchmark, write_csv_report, write_md_report,
)
from cortex_sync.workspace import Workspace  # noqa: E402


def test_percentile_basic():
    assert _percentile([], 50) == 0.0
    assert _percentile([1.0], 50) == 1.0
    assert _percentile([1.0, 2.0, 3.0], 50) == 2.0
    # Standard linear interpolation
    assert _percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.5


def test_run_benchmark_produces_report_shape(tmp_path):
    """Tiny inputs to keep the test fast (~100ms)."""
    report = run_benchmark(
        sizes=[20, 40], n_verifies_per_bundle=5,
        workspace_root=tmp_path / "ws",
    )
    assert "bundles" in report
    assert "gate" in report
    assert len(report["bundles"]) == 2
    for b in report["bundles"]:
        assert b["n_chunks"] in (20, 40)
        assert b["load_seconds"] >= 0
        assert "warm_p50_seconds" in b
        assert "warm_p95_seconds" in b
        assert "warm_p99_seconds" in b
    g = report["gate"]
    assert "passed" in g
    assert g["smallest_chunk_count"] == 20


def test_csv_report_appends_across_runs(tmp_path):
    """Two successive write_csv_report calls should produce a CSV
    with one header and two data rows (one per bundle per run)."""
    report = {
        "timestamp_utc": "2026-05-17T00:00:00",
        "n_verifies_per_bundle": 5,
        "bundles": [{
            "bundle_id": "b1", "n_chunks": 20,
            "load_seconds": 0.01, "cold_verify_seconds": 0.02,
            "warm_p50_seconds": 0.015, "warm_p95_seconds": 0.025,
            "warm_p99_seconds": 0.03, "warm_mean_seconds": 0.018,
        }],
        "gate": {"passed": True},
    }
    csv_path = tmp_path / "hot_swap.csv"
    write_csv_report(report, csv_path)
    write_csv_report(report, csv_path)
    with open(csv_path) as f:
        rows = list(csv.reader(f))
    # 1 header + 2 data rows (one per call)
    assert len(rows) == 3
    assert rows[0][0] == "timestamp_utc"
    assert rows[1][1] == "20"
    assert rows[2][1] == "20"


def test_md_report_appends_across_runs(tmp_path):
    report = {
        "timestamp_utc": "2026-05-17T00:00:00",
        "n_verifies_per_bundle": 5,
        "bundles": [{
            "bundle_id": "b1", "n_chunks": 20,
            "load_seconds": 0.01, "cold_verify_seconds": 0.02,
            "warm_p50_seconds": 0.015, "warm_p95_seconds": 0.025,
            "warm_p99_seconds": 0.03, "warm_mean_seconds": 0.018,
        }],
        "gate": {
            "rule": "max_load < 2 * smallest_verify_p50",
            "max_load_seconds": 0.01, "threshold_seconds": 0.03,
            "passed": True,
        },
    }
    md_path = tmp_path / "hot_swap.md"
    write_md_report(report, md_path)
    write_md_report(report, md_path)
    text = md_path.read_text(encoding="utf-8")
    # Header appears once; per-run section twice.
    assert text.count("# Hot-swap benchmark history") == 1
    assert text.count("## Run 2026-05-17T00:00:00") == 2
    assert "PASS" in text


def test_shape_report_gate_calculation():
    """Gate logic: max_load < 2 * smallest_verify_p50."""
    from hot_swap import BundleResult  # noqa: E402
    # Smallest: 100 chunks, p50 verify = 0.01s, so threshold = 0.02s.
    # Biggest load is 0.015s → should PASS.
    r1 = BundleResult(
        bundle_id="b1", n_chunks=100, load_seconds=0.005,
        verify_seconds=[0.01] * 10,
    )
    r2 = BundleResult(
        bundle_id="b2", n_chunks=1000, load_seconds=0.015,
        verify_seconds=[0.012] * 10,
    )
    report = _shape_report([r1, r2], n_verifies=10)
    g = report["gate"]
    assert g["smallest_chunk_count"] == 100
    assert g["max_load_seconds"] == 0.015
    assert abs(g["smallest_verify_p50_seconds"] - 0.01) < 1e-9
    assert g["passed"] is True

    # Now a failing case: biggest load is 0.05s, threshold still 0.02s.
    r3 = BundleResult(
        bundle_id="b3", n_chunks=10000, load_seconds=0.05,
        verify_seconds=[0.04] * 10,
    )
    report = _shape_report([r1, r3], n_verifies=10)
    assert report["gate"]["passed"] is False


def test_synthetic_bundle_is_loadable_by_factory(tmp_path):
    """The bundle built by _build_synthetic_bundle must be a real
    bundle the factory can load and use for verify."""
    from cortex_sync.factory import VerifyEngineFactory
    from cortex_sync.packager import write_active
    from cortex_corpus.aliases import load_aliases
    from cortex_corpus.ontology import load_ontology
    from cortex_audit.writer import AuditWriter

    workspace = Workspace.at(tmp_path / "ws")
    bundle_id = "bench_test_aaaa1234"
    _build_synthetic_bundle(
        workspace.bundles_root / bundle_id, bundle_id, n_chunks=20,
    )
    write_active(workspace.active_marker, bundle_id)
    audit = AuditWriter.open(
        workspace.root / ".audit.sqlite",
        REPO / "packages/audit/src/cortex_audit/schema/audit.sql",
    )
    factory = VerifyEngineFactory(
        workspace=workspace,
        ontology=load_ontology(
            REPO / "corpus/ontology/cortex.yaml",
        ),
        aliases=load_aliases(REPO / "corpus/aliases.yaml"),
        audit=audit,
        manifest_schema_path=(
            REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
        ),
    )
    engine = factory.get_engine()
    assert engine is not None
    out = engine.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    assert out.result.run_id
