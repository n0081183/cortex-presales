"""Tests for the environment and dependency check modules.

We don't try to assert exact platform output (the test runs on
whatever the CI box is). Instead we assert:

  * Each check returns a CheckResult of the expected name/category.
  * Required-package checks return ERROR when import fails.
  * External-tool checks honor the severity table.
"""
from __future__ import annotations

import importlib
from unittest.mock import patch

from cortex_doctor._base import Severity
from cortex_doctor.checks import dependencies, environment


def test_environment_checks_all_run_and_have_correct_category():
    """The module's ``checks()`` function should return a list of
    callables, each producing a CheckResult tagged with the
    ``environment`` category."""
    fns = environment.checks()
    assert len(fns) == 4
    for fn in fns:
        r = fn()
        assert r.category == "environment"


def test_python_version_check_passes_on_current_interpreter():
    """The doctor runs on Python >= 3.11 (project requires it). The
    check should report OK; if it doesn't, the constants need an
    update."""
    r = environment.check_python_version()
    assert r.severity == Severity.OK
    assert r.name == "python-version"


def test_os_check_returns_known_severity():
    """OS check should always classify as OK or INFO (or WARN on
    an unrecognized OS). Anything else is a bug."""
    r = environment.check_operating_system()
    assert r.severity in (Severity.OK, Severity.INFO, Severity.WARN)
    assert r.name == "os"


def test_required_package_check_reports_missing_module_as_error():
    """Wire dependencies._check_one_required_package against a name
    that won't import. Should return ERROR with a pip hint."""
    r = dependencies._check_one_required_package(
        "this_module_definitely_does_not_exist_xyz_123",
    )
    assert r.severity == Severity.ERROR
    assert r.name.startswith("py-package:")
    assert r.fix_hint is not None
    assert "pip install" in r.fix_hint


def test_required_package_check_reports_present_module_as_ok():
    """``json`` is always importable on any supported Python."""
    r = dependencies._check_one_required_package("json")
    assert r.severity == Severity.OK


def test_optional_package_missing_returns_warn_not_error():
    """Missing optional packages must surface as WARN — the system
    runs without them."""
    r = dependencies._check_one_optional_package(
        "this_is_not_a_real_package_xyz_456",
        "test reason",
    )
    assert r.severity == Severity.WARN
    assert "test reason" in (r.detail or "")


def test_external_tool_missing_severity_honors_table_entry():
    """When ``shutil.which`` returns None, the result severity
    should match the entry in the constants table."""
    with patch.object(dependencies.shutil, "which", return_value=None):
        r = dependencies._check_external_tool(
            "totally-not-real-bin", "warn", "for testing",
        )
        assert r.severity == Severity.WARN
        r2 = dependencies._check_external_tool(
            "totally-not-real-bin", "info", "for testing",
        )
        assert r2.severity == Severity.INFO


def test_external_tool_present_returns_ok_with_path_in_detail():
    """When the tool is found, the path goes in ``detail``."""
    # ``python3`` (or python) is found on any reasonable host.
    import shutil
    path = shutil.which("python3") or shutil.which("python")
    if path is None:
        return  # extremely degenerate test env
    with patch.object(
        dependencies.shutil, "which", return_value=path,
    ):
        r = dependencies._check_external_tool(
            "python3", "warn", "for testing",
        )
        assert r.severity == Severity.OK
        assert path in (r.detail or "")


def test_dependencies_checks_includes_all_required_and_optional():
    """The dynamic factory should yield one check per required
    package + one per optional + one per external tool."""
    from cortex_doctor.constants import (
        EXTERNAL_TOOLS, OPTIONAL_PACKAGES, REQUIRED_PACKAGES,
    )
    fns = dependencies.checks()
    expected = (
        len(REQUIRED_PACKAGES)
        + len(OPTIONAL_PACKAGES)
        + len(EXTERNAL_TOOLS)
    )
    assert len(fns) == expected


def test_safe_version_does_not_raise_on_garbage_binary():
    """A non-existent path passed to _safe_version returns "" rather
    than raising — the caller treats empty version as "unknown"."""
    result = dependencies._safe_version("/path/that/does/not/exist/bin")
    assert result == ""
