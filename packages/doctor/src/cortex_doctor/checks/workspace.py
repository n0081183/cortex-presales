"""Workspace and repo layout checks.

Workspace = a runtime directory the application writes to
(``$CORTEX_WORKSPACE`` or ``./workspace``). Has a fixed layout of
subdirectories used by the pipeline stages — see
:data:`cortex_doctor.constants.EXPECTED_WORKSPACE_DIRS`.

This layer ships safe auto-fixes (just ``mkdir -p``). See
:mod:`cortex_doctor.fix` for the registry.
"""
from __future__ import annotations

import os

from cortex_doctor._base import CheckResult, Severity, time_check
from cortex_doctor.constants import (
    EXPECTED_WORKSPACE_DIRS, REQUIRED_REPO_FILES,
    repo_root, workspace_root,
)


@time_check
def check_workspace_root() -> CheckResult:
    """Does the workspace root exist? If not, we can mkdir it (with
    auto-fix). The doctor refuses to do anything destructive — at
    most it creates the directory and its known children."""
    root = workspace_root()
    if not root.exists():
        return CheckResult(
            name="workspace-root", category="workspace",
            severity=Severity.ERROR,
            summary=f"workspace dir does not exist: {root}",
            fix_hint=(
                "Run `cortex-doctor --fix` to create it, or set "
                "$CORTEX_WORKSPACE to point at an existing dir."
            ),
            auto_fixable=True,
        )
    if not root.is_dir():
        return CheckResult(
            name="workspace-root", category="workspace",
            severity=Severity.ERROR,
            summary=f"workspace path exists but is not a directory: {root}",
            fix_hint=(
                "Move or remove the file at that path, then re-run."
            ),
        )
    return CheckResult(
        name="workspace-root", category="workspace",
        severity=Severity.OK,
        summary=f"workspace at {root}",
    )


def _check_one_subdir(subdir: str) -> CheckResult:
    target = workspace_root() / subdir
    if not target.exists():
        return CheckResult(
            name=f"workspace-dir:{subdir}", category="workspace",
            severity=Severity.WARN,
            summary=f"missing workspace/{subdir}/",
            fix_hint=(
                "Run `cortex-doctor --fix` to create it. It will be "
                "created automatically on first use, but creating it "
                "ahead of time avoids ENOENT surprises in tests."
            ),
            auto_fixable=True,
        )
    if not target.is_dir():
        return CheckResult(
            name=f"workspace-dir:{subdir}", category="workspace",
            severity=Severity.ERROR,
            summary=f"workspace/{subdir} exists but is not a directory",
        )
    return CheckResult(
        name=f"workspace-dir:{subdir}", category="workspace",
        severity=Severity.OK,
        summary=f"workspace/{subdir}/ present",
    )


def _check_one_repo_file(relpath: str) -> CheckResult:
    target = repo_root() / relpath
    if not target.exists():
        return CheckResult(
            name=f"repo-file:{relpath}", category="workspace",
            severity=Severity.ERROR,
            summary=f"required repo file missing: {relpath}",
            detail=f"Expected at {target}.",
            fix_hint=(
                "If you cloned a partial repo, run `git pull` or "
                "re-clone. This file is checked into source."
            ),
        )
    if target.stat().st_size == 0:
        return CheckResult(
            name=f"repo-file:{relpath}", category="workspace",
            severity=Severity.ERROR,
            summary=f"repo file is empty: {relpath}",
            detail=f"Expected at {target}.",
        )
    return CheckResult(
        name=f"repo-file:{relpath}", category="workspace",
        severity=Severity.OK,
        summary=f"{relpath} present "
                f"({target.stat().st_size:,} bytes)",
    )


@time_check
def check_workspace_writable() -> CheckResult:
    """Verify we can actually write to the workspace root. POSIX
    permission bits aren't a complete story on Windows, so the
    most reliable check is to try."""
    root = workspace_root()
    if not root.exists():
        # Surfaced by check_workspace_root; don't double-warn.
        return CheckResult(
            name="workspace-writable", category="workspace",
            severity=Severity.INFO,
            summary="(skipped: workspace dir does not exist)",
        )
    probe = root / ".doctor-write-probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        return CheckResult(
            name="workspace-writable", category="workspace",
            severity=Severity.ERROR,
            summary=f"workspace not writable: {root}",
            detail=f"{type(e).__name__}: {e}",
            fix_hint=(
                "Check filesystem permissions, or set "
                "$CORTEX_WORKSPACE to a path you can write."
            ),
        )
    return CheckResult(
        name="workspace-writable", category="workspace",
        severity=Severity.OK,
        summary="workspace is writable",
    )


def checks():
    fns = [check_workspace_root]
    for d in EXPECTED_WORKSPACE_DIRS:
        fns.append(time_check(lambda d=d: _check_one_subdir(d)))
    fns.append(check_workspace_writable)
    for rel in REQUIRED_REPO_FILES:
        fns.append(time_check(lambda rel=rel: _check_one_repo_file(rel)))
    return fns
