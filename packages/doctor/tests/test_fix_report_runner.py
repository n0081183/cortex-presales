"""Tests for ``cortex_doctor.fix``, ``cortex_doctor.report``, and
end-to-end runner integration."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from cortex_doctor import RunOptions, run
from cortex_doctor._base import (
    CheckResult, DoctorReport, FixResult, Severity,
)
from cortex_doctor.fix import REGISTRY, apply_fix, has_fix
from cortex_doctor.report import render_human, render_json


# ── fix registry ───────────────────────────────────────────────


def test_registry_contains_expected_fixes():
    """The five known auto-fixes must all be registered: workspace
    root + four subdirs + audit DB init."""
    assert "workspace-root" in REGISTRY
    assert "audit-db-present" in REGISTRY
    for sub in ("sources", "parsed", "bundles", "artifacts"):
        assert f"workspace-dir:{sub}" in REGISTRY
    # Total: 1 root + 4 subdirs + 1 audit DB = 6
    assert len(REGISTRY) == 6


def test_has_fix_predicate():
    assert has_fix("workspace-root") is True
    assert has_fix("os") is False  # OS check is not auto-fixable


def test_apply_workspace_root_fix_creates_dir(fresh_workspace):
    f = apply_fix("workspace-root")
    assert f.applied is True
    assert fresh_workspace.exists()
    assert fresh_workspace.is_dir()


def test_apply_audit_db_fix_creates_initialized_db(populated_workspace):
    """The fix should refuse to overwrite an existing audit DB."""
    f = apply_fix("audit-db-present")
    # Already exists from the fixture → refuses.
    assert f.applied is False
    assert "refusing to overwrite" in f.summary


def test_apply_audit_db_fix_creates_when_absent(populated_workspace):
    """Remove the DB then apply: should create an empty schema."""
    (populated_workspace / "audit.sqlite").unlink()
    f = apply_fix("audit-db-present")
    assert f.applied is True
    db = populated_workspace / "audit.sqlite"
    assert db.exists()
    # Sanity: the new file is a real SQLite DB.
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'",
        ).fetchall()
    assert any("schema_meta" in r[0] for r in rows)


def test_apply_unknown_fix_returns_unapplied():
    f = apply_fix("totally-not-a-real-check")
    assert f.applied is False


# ── renderers ──────────────────────────────────────────────────


def _make_report(*results):
    return DoctorReport(
        started_at="2024-01-01T00:00:00+00:00",
        finished_at="2024-01-01T00:00:01+00:00",
        hostname="test", workspace="/tmp/ws",
        results=list(results),
    )


def test_render_human_includes_status_line():
    r = _make_report(
        CheckResult(
            name="a", category="env", severity=Severity.OK,
            summary="ok",
        ),
    )
    text = render_human(r, verbose=False, color=False)
    assert "READY" in text


def test_render_human_default_hides_ok_rows():
    """Non-verbose should omit OK rows so the user focuses on
    issues."""
    r = _make_report(
        CheckResult(name="ok1", category="env",
                    severity=Severity.OK, summary="fine"),
        CheckResult(name="warn1", category="env",
                    severity=Severity.WARN, summary="something"),
    )
    text = render_human(r, verbose=False, color=False)
    assert "warn1" in text
    assert "ok1" not in text


def test_render_human_verbose_shows_ok_rows():
    r = _make_report(
        CheckResult(name="ok1", category="env",
                    severity=Severity.OK, summary="fine"),
    )
    text = render_human(r, verbose=True, color=False)
    assert "ok1" in text


def test_render_human_shows_fix_hint_for_errors():
    r = _make_report(
        CheckResult(
            name="bad", category="env", severity=Severity.ERROR,
            summary="broken", fix_hint="do this",
        ),
    )
    text = render_human(r, verbose=False, color=False)
    assert "do this" in text


def test_render_human_color_off_has_no_ansi():
    r = _make_report(
        CheckResult(name="bad", category="env",
                    severity=Severity.ERROR, summary="x"),
    )
    text = render_human(r, verbose=False, color=False)
    assert "\x1b[" not in text


def test_render_human_color_on_includes_ansi():
    r = _make_report(
        CheckResult(name="bad", category="env",
                    severity=Severity.ERROR, summary="x"),
    )
    text = render_human(r, verbose=False, color=True)
    assert "\x1b[" in text


def test_render_json_is_valid_json_with_status_field():
    r = _make_report(
        CheckResult(name="ok1", category="env",
                    severity=Severity.OK, summary="fine"),
    )
    text = render_json(r)
    parsed = json.loads(text)
    assert parsed["status"] == "ready"
    assert isinstance(parsed["results"], list)
    assert parsed["counts"]["ok"] == 1


def test_render_human_renders_fixes_section():
    r = DoctorReport(
        started_at="2024-01-01T00:00:00+00:00",
        finished_at="2024-01-01T00:00:01+00:00",
        hostname="test", workspace="/tmp/ws",
        results=[CheckResult(
            name="x", category="env",
            severity=Severity.OK, summary="ok",
        )],
        fixes=[FixResult(
            name="workspace-root", applied=True,
            summary="created",
        )],
    )
    text = render_human(r, verbose=False, color=False)
    assert "auto-fixes applied" in text
    assert "created" in text


# ── runner end-to-end ───────────────────────────────────────────


def test_run_returns_report_with_results_and_status(fresh_workspace):
    """A bare run on an unprepared workspace returns a populated
    report with a known status (blocked: workspace dir absent)."""
    report = run(RunOptions())
    assert isinstance(report, DoctorReport)
    assert len(report.results) > 5
    # Without a workspace, status is BLOCKED.
    assert report.status == "blocked"


def test_run_with_fix_creates_workspace_and_succeeds(fresh_workspace):
    """End-to-end: --fix should resolve the workspace-missing ERROR.

    A subsequent run without --fix should report degraded (no
    bundles built yet) but exit 0."""
    first = run(RunOptions(fix=True))
    # Check that the auto-fix ran and created the workspace.
    assert fresh_workspace.exists()
    fix_names = [f.name for f in first.fixes]
    assert "workspace-root" in fix_names
    # Run again without --fix: workspace exists now.
    second = run(RunOptions())
    assert second.is_ready
    # Status should be 'degraded' (no bundles built — not auto-fixable).
    assert second.status in ("ready", "degraded")


def test_run_with_log_file_writes_jsonl(
    fresh_workspace, tmp_path,
):
    log_path = tmp_path / "doctor.jsonl"
    run(RunOptions(log_file=log_path))
    assert log_path.exists()
    lines = log_path.read_text().strip().split("\n")
    # At least: run_start, several check_complete, run_complete
    assert len(lines) > 3
    first = json.loads(lines[0])
    assert first["event"] == "run_start"
    last = json.loads(lines[-1])
    assert last["event"] == "run_complete"
    assert "status" in last


def test_run_diagnose_mode_changes_artifact_check_details(
    populated_workspace,
):
    """Diagnose mode should add row-count info to the audit DB
    integrity result."""
    report = run(RunOptions(diagnose=True))
    integrity = next(
        r for r in report.results if r.name == "audit-db-integrity"
    )
    # In diagnose mode, the summary mentions audit_log.
    assert (
        "audit_log rows" in integrity.summary
        or "audit_log table" in integrity.summary
    )


def test_run_continues_when_a_check_raises(monkeypatch):
    """If a check function raises, the runner should record an
    ERROR for that check and continue with the rest of the run —
    not bubble the exception."""
    from cortex_doctor.checks import environment as env_module

    def explosive_check():
        raise RuntimeError("kaboom")

    monkeypatch.setattr(
        env_module, "checks",
        lambda: [explosive_check, env_module.check_python_version],
    )
    report = run(RunOptions())
    # Run still completes and includes results.
    assert len(report.results) > 0
    # Some result must be an ERROR with "exception" in its summary.
    assert any(
        r.severity == Severity.ERROR
        and "exception" in r.summary.lower()
        for r in report.results
    )
    # The check after the explosion still ran.
    assert any(
        r.name == "python-version" for r in report.results
    )
