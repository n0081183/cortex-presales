"""Wave F item 2: tests for cortex_audit.stats."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from cortex_audit.stats import (
    compute_confidence_histogram, compute_gate_rates,
    compute_scope_hint_rate, compute_stage_timings,
    render_json_report, render_text_report,
)
from cortex_audit.reader import AuditRow


def _row(stage: str, run_id: str = "r1", duration_ms=0,
         ir: dict | None = None, ir_kind: str = "x") -> AuditRow:
    return AuditRow(
        id=0, run_id=run_id, stage=stage, ir_version=1,
        ir_kind=ir_kind,
        ir_json=json.dumps(ir or {}),
        duration_ms=duration_ms,
        created_at="2026-05-17T00:00:00+00:00",
    )


# ─── compute_stage_timings ────────────────────────────────────────


def test_stage_timings_percentiles():
    rows = [_row("parse", duration_ms=d) for d in [1, 2, 3, 4, 100]]
    out = compute_stage_timings(rows)
    assert len(out) == 1
    t = out[0]
    assert t.stage == "parse"
    assert t.count == 5
    assert t.has_timing_data
    assert t.p50_ms == 3
    assert t.max_ms == 100


def test_stage_timings_no_data_flagged():
    rows = [
        AuditRow(id=0, run_id="r", stage="old", ir_version=1,
                 ir_kind="x", ir_json="{}", duration_ms=None,
                 created_at="t"),
    ]
    out = compute_stage_timings(rows)
    assert len(out) == 1
    assert not out[0].has_timing_data
    assert out[0].count == 1


def test_stage_timings_orders_by_count_desc():
    rows = (
        [_row("parse", duration_ms=1) for _ in range(5)]
        + [_row("rare", duration_ms=2) for _ in range(2)]
    )
    out = compute_stage_timings(rows)
    assert [t.stage for t in out] == ["parse", "rare"]


# ─── compute_gate_rates ───────────────────────────────────────────


def _run_decisive(run_id: str) -> list[AuditRow]:
    return [
        _row("run_meta", run_id=run_id,
             ir={"product_scope": ["xsiam"]}),
        _row("analysis_result", run_id=run_id, ir={
            "overall_support_kind": "native",
            "overall_confidence": 0.8,
            "per_product": [{"downgrade_reasons": []}],
        }),
    ]


def _run_inconclusive(run_id: str, reason_text: str) -> list[AuditRow]:
    return [
        _row("run_meta", run_id=run_id, ir={"product_scope": ["xsiam"]}),
        _row("analysis_result", run_id=run_id, ir={
            "overall_support_kind": "inconclusive",
            "overall_confidence": 0.0,
            "per_product": [{"downgrade_reasons": [reason_text]}],
        }),
    ]


def test_gate_rates_classifies_decisive():
    runs = [_run_decisive(f"r{i}") for i in range(3)]
    out = compute_gate_rates(runs)
    assert out["decisive"][0] == 3
    assert out["decisive"][1] == 1.0


def test_gate_rates_classifies_capability_mismatch():
    runs = [_run_inconclusive(
        "r1", "requirement asks about ['edr']; evidence is about ['ueba']"
    )]
    out = compute_gate_rates(runs)
    assert out["capability_mismatch"][0] == 1


def test_gate_rates_classifies_no_evidence():
    runs = [_run_inconclusive("r1", "no chunks matched the requirement")]
    out = compute_gate_rates(runs)
    assert out["no_evidence"][0] == 1


def test_gate_rates_classifies_unresolved_terms():
    runs = [_run_inconclusive("r1", "unresolved domain terms: FOO")]
    out = compute_gate_rates(runs)
    assert out["unresolved_terms"][0] == 1


def test_gate_rates_direct_scope_mismatch_takes_priority():
    """A scope_mismatch row should win over downgrade-text inference."""
    run = [
        _row("run_meta", ir={"product_scope": ["xsiam"]}),
        _row("scope_mismatch"),
        _row("analysis_result", ir={
            "overall_support_kind": "inconclusive",
            "overall_confidence": 0.0,
            "per_product": [{"downgrade_reasons": ["unresolved terms"]}],
        }),
    ]
    out = compute_gate_rates([run])
    assert out["scope_mismatch"][0] == 1
    assert out["unresolved_terms"][0] == 0


# ─── scope_hint rate ──────────────────────────────────────────────


def test_scope_hint_narrowed_counted(monkeypatch):
    # Pretend full ontology has 5 products.
    monkeypatch.setattr("cortex_audit.stats._full_ontology_size",
                        lambda: 5)
    runs = [
        [_row("run_meta", ir={"product_scope": ["xsiam"]})],         # narrowed
        [_row("run_meta", ir={"product_scope": ["xsiam", "xdr"]})],  # narrowed
        [_row("run_meta",
              ir={"product_scope": ["a", "b", "c", "d", "e"]})],    # full
    ]
    n, total, frac = compute_scope_hint_rate(runs)
    assert n == 2
    assert total == 3
    assert abs(frac - 2/3) < 1e-9


def test_scope_hint_handles_no_run_meta():
    """Runs without a run_meta row (corrupt audit) shouldn't crash."""
    runs = [[_row("parse")]]
    n, total, frac = compute_scope_hint_rate(runs)
    assert n == 0 and total == 0 and frac == 0.0


# ─── confidence histogram ─────────────────────────────────────────


def test_confidence_histogram_splits_decisive_inconclusive():
    runs = [
        [_row("analysis_result", run_id="a", ir={
            "overall_support_kind": "native", "overall_confidence": 0.72,
            "per_product": [],
        })],
        [_row("analysis_result", run_id="b", ir={
            "overall_support_kind": "inconclusive", "overall_confidence": 0.0,
            "per_product": [],
        })],
        [_row("analysis_result", run_id="c", ir={
            "overall_support_kind": "partial", "overall_confidence": 0.55,
            "per_product": [],
        })],
    ]
    hist, dec, inc = compute_confidence_histogram(runs)
    assert dec == 2
    assert inc == 1
    # 0.72 is in [0.7, 0.8); 0.55 in [0.5, 0.6)
    counts = {f"{lo:.1f}": c for lo, _, c in hist}
    assert counts["0.7"] == 1
    assert counts["0.5"] == 1


# ─── End-to-end CLI through a sqlite ──────────────────────────────


def test_render_text_smokes_against_real_audit(
    tmp_path: Path, monkeypatch,
):
    """Build a 2-run audit and confirm render doesn't blow up."""
    audit_path = tmp_path / "audit.sqlite"
    schema = """
    CREATE TABLE audit_log (
        id INTEGER PRIMARY KEY,
        run_id TEXT, stage TEXT, ir_version INTEGER,
        ir_kind TEXT, ir_json TEXT, duration_ms INTEGER,
        created_at TEXT
    );
    """
    conn = sqlite3.connect(audit_path)
    conn.executescript(schema)
    rows = [
        ("r1", "run_meta", 1, "m", '{"product_scope":["xsiam"]}', None, "t"),
        ("r1", "parse", 1, "p", "{}", 2, "t"),
        ("r1", "analysis_result", 1, "a",
         '{"overall_support_kind":"native","overall_confidence":0.85,'
         '"per_product":[{"downgrade_reasons":[]}]}', 1, "t"),
        ("r2", "run_meta", 1, "m",
         '{"product_scope":["xsiam","xdr","xsoar","xpanse","agentix"]}',
         None, "t"),
        ("r2", "parse", 1, "p", "{}", 5, "t"),
        ("r2", "analysis_result", 1, "a",
         '{"overall_support_kind":"inconclusive","overall_confidence":0,'
         '"per_product":[{"downgrade_reasons":["no chunks matched"]}]}',
         0, "t"),
    ]
    for r in rows:
        conn.execute(
            "INSERT INTO audit_log (run_id, stage, ir_version, ir_kind, "
            "ir_json, duration_ms, created_at) VALUES (?,?,?,?,?,?,?)",
            r,
        )
    conn.commit()
    conn.close()

    txt = render_text_report(audit_path, since_iso=None)
    assert "2 runs" in txt
    assert "decisive" in txt
    assert "no_evidence" in txt
    assert "parse" in txt

    js = render_json_report(audit_path, since_iso=None)
    assert js["run_count"] == 2
    assert js["gate_rates"]["no_evidence"]["count"] == 1
    assert js["gate_rates"]["decisive"]["count"] == 1
