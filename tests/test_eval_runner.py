"""Unit tests for eval/runner.py.

Validates the harness machinery — schema parsing, engine construction,
metrics computation — using a synthetic case in tmp_path. Separate
from the actual gold set so this test stays fast and deterministic
regardless of what's in eval/gold/verify/.

The full gold set itself is exercised by `make eval-gold`, which is
gated in CI (see Makefile).
"""
from pathlib import Path

import pytest
import yaml

from eval.case_schema import GoldCase, load_case, load_cases
from eval.runner import (
    DEFAULT_GOLD_DIR, build_report, run, run_case,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _synthetic_case_yaml() -> dict:
    """The smallest gold case that exercises the full pipeline."""
    return {
        "case_id": "synthetic_native",
        "language": "en",
        "requirement": "Does Cortex XSIAM provide UEBA natively?",
        "product_scope": ["xsiam"],
        "corpus": [{
            "publication_id": "synthetic_doc",
            "topic_id": "ueba",
            "product_id": "xsiam",
            "text": "Cortex XSIAM natively supports UEBA out of the box.",
            "breadcrumb": ["Cortex XSIAM", "UEBA"],
            "age_days": 30,
        }],
        "expected": {
            "support_kind": "native",
            "confidence_min": 0.45,
            "confidence_max": 1.00,
            "min_citation_count": 1,
        },
    }


def test_case_schema_loads_a_minimal_valid_case(tmp_path: Path):
    case_yaml = tmp_path / "case.yaml"
    case_yaml.write_text(yaml.safe_dump(_synthetic_case_yaml()), encoding="utf-8")
    case = load_case(case_yaml)
    assert isinstance(case, GoldCase)
    assert case.case_id == "synthetic_native"
    assert case.expected.support_kind == "native"


def test_case_schema_rejects_unknown_field(tmp_path: Path):
    raw = _synthetic_case_yaml()
    raw["unknown_top_level"] = "boom"
    case_yaml = tmp_path / "case.yaml"
    case_yaml.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(Exception) as exc:
        load_case(case_yaml)
    assert "unknown_top_level" in str(exc.value).lower() or \
           "extra" in str(exc.value).lower() or \
           "forbidden" in str(exc.value).lower()


def test_case_schema_rejects_inconclusive_without_reason(tmp_path: Path):
    raw = _synthetic_case_yaml()
    raw["expected"]["support_kind"] = "inconclusive"
    # No inconclusive_reason set.
    case_yaml = tmp_path / "case.yaml"
    case_yaml.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(Exception) as exc:
        load_case(case_yaml)
    assert "inconclusive_reason" in str(exc.value).lower()


def test_case_schema_rejects_inconclusive_reason_on_decisive_verdict(tmp_path: Path):
    raw = _synthetic_case_yaml()
    raw["expected"]["inconclusive_reason"] = "no_evidence"
    case_yaml = tmp_path / "case.yaml"
    case_yaml.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(Exception):
        load_case(case_yaml)


def test_load_cases_rejects_duplicate_case_ids(tmp_path: Path):
    case_dir = tmp_path / "gold"
    case_dir.mkdir()
    raw = _synthetic_case_yaml()
    (case_dir / "a.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    (case_dir / "b.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_cases(case_dir)


def test_runner_executes_a_synthetic_case_and_judges_it_pass(tmp_path: Path):
    """End-to-end: write a case, run it, expect PASS."""
    case_dir = tmp_path / "gold"
    case_dir.mkdir()
    (case_dir / "synthetic_native.yaml").write_text(
        yaml.safe_dump(_synthetic_case_yaml()), encoding="utf-8",
    )

    report = run(
        gold_dir=case_dir,
        reports_dir=tmp_path / "reports",
        smoke=False,
        verbose=False,
    )
    assert report.fail_count == 0, (
        f"expected 0 failures, got {report.fail_count}: "
        f"{[(r.case_id, r.failures) for r in report.results if not r.passed]}"
    )
    assert report.pass_count == 1


def test_runner_executes_and_judges_a_failing_case(tmp_path: Path):
    """A case whose expected band is intentionally too tight should FAIL."""
    raw = _synthetic_case_yaml()
    raw["case_id"] = "synthetic_native_too_tight"
    raw["expected"]["confidence_min"] = 0.999  # unreachable
    raw["expected"]["confidence_max"] = 1.000
    case_dir = tmp_path / "gold"
    case_dir.mkdir()
    (case_dir / "c.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")

    report = run(
        gold_dir=case_dir,
        reports_dir=tmp_path / "reports",
        smoke=False,
        verbose=False,
    )
    assert report.fail_count == 1
    failing = [r for r in report.results if not r.passed][0]
    assert any("confidence" in f for f in failing.failures)


def test_metrics_confusion_matrix_diagonal_when_all_correct(tmp_path: Path):
    """Pre-condition: when all predictions match expected, the confusion
    matrix is diagonal (off-diagonal entries are 0)."""
    case_dir = tmp_path / "gold"
    case_dir.mkdir()
    raw = _synthetic_case_yaml()
    (case_dir / "x.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    report = run(
        gold_dir=case_dir,
        reports_dir=tmp_path / "reports",
        smoke=False, verbose=False,
    )
    for (exp, pred), count in report.confusion.items():
        if exp == pred:
            assert count >= 1
        else:
            assert count == 0


def test_smoke_mode_picks_one_per_bucket(tmp_path: Path):
    """Smoke mode dedups by (language, expected_kind)."""
    case_dir = tmp_path / "gold"
    case_dir.mkdir()
    a = _synthetic_case_yaml()
    b = _synthetic_case_yaml()
    b["case_id"] = "synthetic_native_2"
    # Same (language=en, expected=native) bucket — smoke should pick only one.
    (case_dir / "a.yaml").write_text(yaml.safe_dump(a), encoding="utf-8")
    (case_dir / "b.yaml").write_text(yaml.safe_dump(b), encoding="utf-8")
    report = run(
        gold_dir=case_dir,
        reports_dir=tmp_path / "reports",
        smoke=True, verbose=False,
    )
    assert len(report.results) == 1


# ─── The actual shipped gold set (lightweight integration check) ──


def test_shipped_gold_set_loads():
    """All shipped gold cases under eval/gold/verify/ parse under the
    schema. This catches YAML typos in PRs that add new cases."""
    cases = load_cases(DEFAULT_GOLD_DIR)
    assert len(cases) >= 30, (
        f"expected ≥30 gold cases for Wave B.5 coverage, got {len(cases)}"
    )
    en = [c for c in cases if c.language == "en"]
    pl = [c for c in cases if c.language == "pl"]
    assert len(en) >= 15, f"need ≥15 EN cases, got {len(en)}"
    assert len(pl) >= 15, f"need ≥15 PL cases, got {len(pl)}"


def test_shipped_gold_set_covers_required_categories():
    """Coverage assertion: collectively, the 30 cases hit every
    category the Wave B.5 brief calls out."""
    cases = load_cases(DEFAULT_GOLD_DIR)
    decisive_kinds = {
        c.expected.support_kind for c in cases
        if c.expected.support_kind != "inconclusive"
    }
    inconclusive_reasons = {
        c.expected.inconclusive_reason for c in cases
        if c.expected.support_kind == "inconclusive"
    }
    required_decisive = {"native", "integration", "bundle", "partial", "unsupported"}
    required_inconclusive = {
        "no_evidence", "unresolved_terms", "contradictions", "scope_mismatch",
    }
    missing_decisive = required_decisive - decisive_kinds
    missing_inconclusive = required_inconclusive - inconclusive_reasons
    assert not missing_decisive, f"missing decisive coverage: {missing_decisive}"
    assert not missing_inconclusive, (
        f"missing inconclusive coverage: {missing_inconclusive}"
    )
