"""Dependency checks.

Two flavors:

  * Python packages — attempted via ``importlib.import_module`` so
    no parsing of requirements files and no shelling to pip. If the
    package imports cleanly, it's installed (against THIS
    interpreter — the one running the doctor).

  * External tools — looked up on PATH via :func:`shutil.which`.
    Missing tools surface at the severity declared in
    ``EXTERNAL_TOOLS``.

No auto-fix at this layer. Installing packages is the user's
choice (which package manager, which scope) — we surface the
recommendation but don't run pip ourselves.
"""
from __future__ import annotations

import shutil
import subprocess

from cortex_doctor._base import CheckResult, Severity, time_check
from cortex_doctor.constants import (
    EXTERNAL_TOOLS, OPTIONAL_PACKAGES, REQUIRED_PACKAGES,
)


def _check_one_required_package(mod_name: str) -> CheckResult:
    """Verify a required Python package is importable.

    Uses a subprocess so the check reflects the CURRENT interpreter's
    environment exactly — avoids false negatives on paths that confuse
    importlib's spec-finder (e.g. paths with spaces on macOS).
    """
    import subprocess as _sub
    import sys as _sys
    result = _sub.run(
        [_sys.executable, "-c", f"import {mod_name}"],
        capture_output=True,
    )
    if result.returncode != 0:
        return CheckResult(
            name=f"py-package:{mod_name}", category="dependencies",
            severity=Severity.ERROR,
            summary=f"Missing required Python package: {mod_name}",
            detail=(result.stderr.decode(errors="replace").strip()
                    or f"import {mod_name} failed"),
            fix_hint=(
                f"Run `uv sync --all-extras` from the repo root. "
                f"If you are not using uv, activate your venv and run "
                f"`pip install -e packages/web/backend`. "
                f"Package needed: {mod_name}."
            ),
        )
    return CheckResult(
        name=f"py-package:{mod_name}", category="dependencies",
        severity=Severity.OK,
        summary=f"{mod_name} importable",
    )


def _check_one_optional_package(
    mod_name: str, reason: str,
) -> CheckResult:
    import subprocess as _sub
    import sys as _sys
    result = _sub.run(
        [_sys.executable, "-c", f"import {mod_name}"],
        capture_output=True,
    )
    if result.returncode != 0:
        return CheckResult(
            name=f"py-package-opt:{mod_name}", category="dependencies",
            severity=Severity.WARN,
            summary=f"Optional package missing: {mod_name}",
            detail=f"Used for: {reason}.",
            fix_hint=(
                f"`uv sync --all-extras` (includes optional extras) "
                f"or `pip install {mod_name}` to add manually."
            ),
        )
    return CheckResult(
        name=f"py-package-opt:{mod_name}", category="dependencies",
        severity=Severity.OK,
        summary=f"{mod_name} (optional) importable",
    )


def _check_external_tool(
    binary: str, severity_str: str, reason: str,
) -> CheckResult:
    """Probe a binary on PATH. Severity for "missing" is provided
    by the constants table — some tools are warns, others infos."""
    path = shutil.which(binary)
    if path is None:
        sev = {
            "ok": Severity.OK, "info": Severity.INFO,
            "warn": Severity.WARN, "error": Severity.ERROR,
        }[severity_str]
        return CheckResult(
            name=f"tool:{binary}", category="dependencies",
            severity=sev,
            summary=f"{binary} not found on PATH",
            detail=f"Used for: {reason}.",
            fix_hint=(
                f"Install {binary} via your platform's package "
                "manager."
            ),
        )
    # Try to extract a version with --version. Best-effort; some
    # tools (e.g. older `git`) print to stderr or exit non-zero.
    version = _safe_version(path)
    return CheckResult(
        name=f"tool:{binary}", category="dependencies",
        severity=Severity.OK,
        summary=f"{binary} {version}".strip(),
        detail=path,
    )


def _safe_version(path: str) -> str:
    """Best-effort ``--version`` query. Returns an empty string on
    failure; never raises. Timeout protects against tools that
    hang waiting for input (looking at you, some `git` configs)."""
    try:
        proc = subprocess.run(
            [path, "--version"],
            capture_output=True, text=True, timeout=3, check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return ""
    out = (proc.stdout or proc.stderr or "").strip().splitlines()
    return out[0] if out else ""


def checks():
    """Build the dependency check list dynamically from the
    constants tables. The runner sees a single flat list — the
    grouping happens in the report renderer via ``category``."""
    fns = []
    for pkg in REQUIRED_PACKAGES:
        # Default args bind ``pkg`` at lambda-creation time; without
        # this, all closures would reference the last loop value.
        fns.append(time_check(
            lambda pkg=pkg: _check_one_required_package(pkg),
        ))
    for pkg, reason in OPTIONAL_PACKAGES:
        fns.append(time_check(
            lambda pkg=pkg, reason=reason:
                _check_one_optional_package(pkg, reason),
        ))
    for binary, sev, reason in EXTERNAL_TOOLS:
        fns.append(time_check(
            lambda binary=binary, sev=sev, reason=reason:
                _check_external_tool(binary, sev, reason),
        ))
    return fns
