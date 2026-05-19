"""Wave F item 2: tests for the operator stats CLI."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eval.stats import (
    _classify_gate, _percentile, confidence_distribution,
    gates, scope_hints, stage_latency,
)


# ─── _classify_gate unit ──────────────────────────────────────────


def test_classify_gate_scope_mismatch():
    assert _classify_gate(
        ["requirement targeted XDR but scope is xsiam — scope_mismatch"]
    ) == "scope_mismatch"
    assert _classify_gate(
        ["product XDR not in requested scope"]
    ) == "scope_mismatch"


def test_classify_gate_capability_mismatch():
    assert _classify_gate(
        ["requirement asks about ['edr']; evidence is about ['ueba']; "
         "no shared content tokens"]
    ) == "capability_mismatch"


def test_classify_gate_unresolved():
    assert _classify_gate(
        ["unresolved domain terms: FROBNICATOR"]
    ) == "unresolved_terms"


def test_classify_gate_contradictions():
    assert _classify_gate(
        ["2 contradictory claim pair(s) detected"]
    ) == "contradictions"


def test_classify_gate_no_evidence():
    assert _classify_gate(
        ["no chunks matched the requirement"]
    ) == "no_evidence"


def test_classify_gate_low_confidence():
    assert _classify_gate(
        ["no support-hint claim extractors fired"]
    ) == "low_confidence"


def test_classify_gate_timeout():
    assert _classify_gate(
        ["stage 'extract_evidence' exceeded 2.00s timeout"]
    ) == "stage_timeout"


def test_classify_gate_unknown():
    assert _classify_gate(["some unknown reason"]) is None
    assert _classify_gate([]) is None


# ─── _percentile unit ─────────────────────────────────────────────


def test_percentile_basic():
    assert _percentile([1.0, 2.0, 3.0, 4.0, 5.0], 50) == 3.0
    assert _percentile([1.0, 2.0, 3.0, 4.0, 5.0], 95) == 5.0


def test_percentile_empty():
    assert _percentile([], 50) == 0.0


def test_percentile_single():
    assert _percentile([42.0], 99) == 42.0


# ─── stage_latency / gates / confidence integration ───────────────


def _seed_audit(tmp_path: Path) -> Path:
    """Build a tiny audit.sqlite with two synthetic runs:
    one decisive native, one inconclusive(no_evidence)."""
    p = tmp_path / "audit.sqlite"
    conn = sqlite3.connect(p)
    conn.executescript("""
        CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            ir_version INTEGER NOT NULL,
            ir_kind TEXT NOT NULL,
            ir_json TEXT NOT NULL,
            duration_ms INTEGER,
            created_at TEXT NOT NULL
        );
        -- Decisive run.
        INSERT INTO audit_log VALUES
            (1, 'r1', 'parse', 1, 'dict', '{}', 5,  '2026-01-01T00:00:00Z'),
            (2, 'r1', 'retrieve', 1, 'dict', '{}', 30, '2026-01-01T00:00:01Z'),
            (3, 'r1', 'extract_evidence', 1, 'dict', '{}', 80, '2026-01-01T00:00:02Z'),
            (4, 'r1', 'calibrate', 1, 'CalibrationOutput', '{"per_product":[{"product_id":"xsiam","support_kind":"native","confidence":0.85,"downgrade_reasons":[]}],"overall_support_kind":"native","overall_confidence":0.85,"requires_dc_review":false}', 1, '2026-01-01T00:00:03Z');
        -- Inconclusive run hitting no_evidence.
        INSERT INTO audit_log VALUES
            (5, 'r2', 'parse', 1, 'dict', '{}', 4, '2026-01-01T01:00:00Z'),
            (6, 'r2', 'retrieve', 1, 'dict', '{}', 25, '2026-01-01T01:00:01Z'),
            (7, 'r2', 'extract_evidence', 1, 'dict', '{}', 60, '2026-01-01T01:00:02Z'),
            (8, 'r2', 'calibrate', 1, 'CalibrationOutput', '{"per_product":[{"product_id":"xsiam","support_kind":"inconclusive","confidence":0.0,"downgrade_reasons":["no chunks matched the requirement"]}],"overall_support_kind":"inconclusive","overall_confidence":0.0,"requires_dc_review":true}', 1, '2026-01-01T01:00:03Z');
    """)
    conn.commit()
    conn.close()
    return p


def test_stage_latency_aggregates(tmp_path: Path):
    p = _seed_audit(tmp_path)
    conn = sqlite3.connect(p); conn.row_factory = sqlite3.Row
    out = stage_latency(conn)
    assert "parse" in out
    assert "extract_evidence" in out
    # extract_evidence has 80 and 60; p50 nearest-rank = 80.
    assert "80.0" in out
    # Pipeline-order rendering puts parse before extract_evidence.
    assert out.index("parse") < out.index("extract_evidence")


def test_gates_counts_decisive_vs_inconclusive(tmp_path: Path):
    p = _seed_audit(tmp_path)
    conn = sqlite3.connect(p); conn.row_factory = sqlite3.Row
    out = gates(conn)
    assert "decisive:           1" in out
    assert "inconclusive:       1" in out
    assert "no_evidence" in out


def test_confidence_distribution_buckets_decisive(tmp_path: Path):
    p = _seed_audit(tmp_path)
    conn = sqlite3.connect(p); conn.row_factory = sqlite3.Row
    out = confidence_distribution(conn)
    # Single decisive verdict at 0.85.
    assert "1 decisive verdicts" in out
    assert "[0.80-0.90)" in out
    lines = [ln for ln in out.splitlines() if "[0.80-0.90)" in ln]
    assert lines and "1" in lines[0]


def test_confidence_distribution_handles_no_decisive(tmp_path: Path):
    # Audit with only inconclusive verdicts.
    p = tmp_path / "audit_inconcl.sqlite"
    conn = sqlite3.connect(p)
    conn.executescript("""
        CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL,
            stage TEXT NOT NULL,
            ir_version INTEGER NOT NULL,
            ir_kind TEXT NOT NULL,
            ir_json TEXT NOT NULL,
            duration_ms INTEGER,
            created_at TEXT NOT NULL
        );
        INSERT INTO audit_log VALUES (1, 'r1', 'calibrate', 1, 'CalibrationOutput',
            '{"overall_support_kind":"inconclusive","overall_confidence":0.0,
              "per_product":[]}', 0, '2026-01-01T00:00:00Z');
    """)
    conn.commit()
    conn.row_factory = sqlite3.Row
    out = confidence_distribution(conn)
    assert "No decisive verdicts" in out


# ─── scope_hints integration ──────────────────────────────────────


def test_scope_hints_classifies_three_sources(tmp_path: Path):
    """Build a fake batch store with one requirement of each scope-source
    category (text-named, context-hinted, fallback). Verify percentages."""
    import json
    p = tmp_path / "batch.sqlite"
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE requirements (
            requirement_id TEXT PRIMARY KEY,
            classification TEXT,
            user_excluded INTEGER DEFAULT 0,
            text TEXT,
            local_context_scope_json TEXT DEFAULT '[]'
        );
    """)
    conn.execute(
        "INSERT INTO requirements VALUES "
        "(?, 'technical', 0, ?, ?)",
        ("r1", "Cortex XSIAM shall provide UEBA.",
         json.dumps([])),  # text names xsiam → text source
    )
    conn.execute(
        "INSERT INTO requirements VALUES "
        "(?, 'technical', 0, ?, ?)",
        ("r2", "The system shall provide UEBA natively.",
         json.dumps(["xsiam"])),  # text anonymous, context hint
    )
    conn.execute(
        "INSERT INTO requirements VALUES "
        "(?, 'technical', 0, ?, ?)",
        ("r3", "The system shall provide professional services.",
         json.dumps([])),  # neither
    )
    conn.commit()

    # Fake audit (unused by scope_hints).
    audit = sqlite3.connect(":memory:")
    out = scope_hints(audit, conn)
    assert "33.3%" in out  # one of each scope source
    assert "local-context saved fallback" in out
