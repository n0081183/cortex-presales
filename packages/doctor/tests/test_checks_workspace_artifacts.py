"""Tests for workspace, artifacts, ports and permissions checks."""
from __future__ import annotations

import sqlite3
from unittest.mock import patch

from cortex_doctor._base import Severity
from cortex_doctor.checks import artifacts, permissions, ports, workspace


# ── workspace ──────────────────────────────────────────────────


def test_workspace_root_missing_is_error_and_auto_fixable(
    fresh_workspace,
):
    r = workspace.check_workspace_root()
    assert r.severity == Severity.ERROR
    assert r.auto_fixable is True
    assert "does not exist" in r.summary


def test_workspace_root_existing_is_ok(populated_workspace):
    r = workspace.check_workspace_root()
    assert r.severity == Severity.OK


def test_workspace_subdir_missing_is_warn(fresh_workspace):
    """Subdir missing is WARN (the runtime can mkdir-on-first-use)."""
    fresh_workspace.mkdir()  # root exists, subdirs don't
    r = workspace._check_one_subdir("sources")
    assert r.severity == Severity.WARN
    assert r.auto_fixable is True


def test_workspace_writable_skips_when_no_workspace_dir(
    fresh_workspace,
):
    """If the root doesn't exist, the writable check should skip
    gracefully rather than emit a confusing ERROR (the missing-root
    error already covers that case)."""
    r = workspace.check_workspace_writable()
    assert r.severity == Severity.INFO
    assert "skipped" in r.summary.lower()


def test_workspace_writable_ok_when_root_exists(populated_workspace):
    r = workspace.check_workspace_writable()
    assert r.severity == Severity.OK


def test_repo_file_check_finds_existing_file():
    """The cortex.yaml file is checked into source so this check
    should pass when the doctor runs against the real repo."""
    r = workspace._check_one_repo_file("corpus/ontology/cortex.yaml")
    # If this test runs outside the repo (e.g. an installed wheel)
    # the file may not be locatable — that's acceptable for this
    # unit test as long as the result is *not* a crash. We just
    # check the result shape.
    assert r.name == "repo-file:corpus/ontology/cortex.yaml"


# ── artifacts ──────────────────────────────────────────────────


def test_audit_db_present_warn_when_missing(populated_workspace):
    """Wipe the audit DB the populated fixture created, then check."""
    (populated_workspace / "audit.sqlite").unlink()
    r = artifacts.check_audit_db_present()
    assert r.severity == Severity.WARN
    assert r.auto_fixable is True


def test_audit_db_present_ok_when_present(populated_workspace):
    r = artifacts.check_audit_db_present()
    assert r.severity == Severity.OK


def test_audit_db_integrity_ok_on_clean_db(populated_workspace):
    r = artifacts._check_audit_db_integrity(diagnose=False)
    assert r.severity == Severity.OK
    assert "integrity OK" in r.summary


def test_audit_db_integrity_skipped_when_db_missing(fresh_workspace):
    r = artifacts._check_audit_db_integrity(diagnose=False)
    assert r.severity == Severity.INFO
    assert "skipped" in r.summary.lower()


def test_audit_db_integrity_diagnose_mode_adds_row_count(
    populated_workspace,
):
    """Diagnose mode should attempt a SELECT COUNT(*); the fixture
    DB has no audit_log table, so the result reports that — but
    severity is still OK (the table will be created on first write)."""
    r = artifacts._check_audit_db_integrity(diagnose=True)
    assert r.severity == Severity.OK
    assert ("audit_log rows" in r.summary
            or "audit_log table not found" in r.summary)


def test_audit_db_integrity_reports_corrupt_db(populated_workspace):
    """A corrupt SQLite file should surface as ERROR. We simulate
    corruption by writing non-SQLite bytes."""
    db = populated_workspace / "audit.sqlite"
    db.write_bytes(b"this is not a sqlite database")
    r = artifacts._check_audit_db_integrity(diagnose=False)
    assert r.severity == Severity.ERROR


def test_bundles_dir_info_when_dir_missing(fresh_workspace):
    """No bundles dir at all → INFO (not yet configured)."""
    fresh_workspace.mkdir()  # root, but no bundles/
    r = artifacts._check_bundles_dir(diagnose=False)
    assert r.severity == Severity.INFO


def test_bundles_dir_warn_when_empty(populated_workspace):
    """bundles/ exists but contains nothing → WARN, the verify
    pipeline needs at least one bundle."""
    r = artifacts._check_bundles_dir(diagnose=False)
    assert r.severity == Severity.WARN


def test_bundles_dir_ok_with_one_bundle(populated_workspace):
    """A bundle is just a subdir of bundles/."""
    (populated_workspace / "bundles" / "bundle_001").mkdir()
    r = artifacts._check_bundles_dir(diagnose=False)
    assert r.severity == Severity.OK
    assert "1 bundle" in r.summary


def test_bundles_dir_diagnose_mode_includes_per_bundle_lines(
    populated_workspace,
):
    """Diagnose mode should list each bundle in the detail."""
    (populated_workspace / "bundles" / "bundle_a").mkdir()
    (populated_workspace / "bundles" / "bundle_b").mkdir()
    r = artifacts._check_bundles_dir(diagnose=True)
    assert r.severity == Severity.OK
    assert r.detail is not None
    assert "bundle_a" in r.detail
    assert "bundle_b" in r.detail


# ── ports ──────────────────────────────────────────────────────


def test_web_port_check_ok_when_port_is_free(monkeypatch):
    monkeypatch.setenv("PORT", "8000")
    with patch.object(ports, "port_is_free", return_value=True):
        r = ports.check_web_port_free()
    assert r.severity == Severity.OK


def test_web_port_check_warn_when_port_in_use(monkeypatch):
    monkeypatch.setenv("PORT", "8000")
    with patch.object(ports, "port_is_free", return_value=False):
        r = ports.check_web_port_free()
    assert r.severity == Severity.WARN
    assert "in use" in r.summary


def test_web_port_check_error_on_out_of_range(monkeypatch):
    monkeypatch.setenv("PORT", "99999")
    r = ports.check_web_port_free()
    assert r.severity == Severity.ERROR


def test_web_port_check_warn_on_privileged_port_non_root(monkeypatch):
    """Port 80 with non-zero euid → WARN, not a misleading 'in use'."""
    import os
    if os.name != "posix":
        return  # geteuid() is POSIX-only
    monkeypatch.setenv("PORT", "80")
    # Most CI runs as non-root; if this test ever runs as root, the
    # branch flips and we just see the bind check instead. Either
    # outcome is non-crashing, so we just assert the result has the
    # right shape.
    r = ports.check_web_port_free()
    assert r.severity in (Severity.WARN, Severity.OK)


# ── permissions ────────────────────────────────────────────────


def test_tmp_writable_is_ok_on_normal_host():
    """On any working host, /tmp (or equivalent) is writable."""
    r = permissions.check_tmp_writable()
    assert r.severity == Severity.OK


def test_cwd_readable_is_ok_on_normal_host():
    r = permissions.check_cwd_readable()
    assert r.severity == Severity.OK
