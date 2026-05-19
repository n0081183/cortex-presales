"""Auto-fix registry.

The doctor is allowed to perform exactly two kinds of write
operations without further confirmation:

  1. **Create directories** the runtime expects (workspace + its
     known subdirs). ``mkdir -p`` is idempotent and adds no data.
  2. **Initialize empty databases** with a known-good schema, but
     only when the file does not yet exist. We never modify an
     existing file.

Everything else (pip installs, OS-level changes, port allocation)
is the operator's call. The doctor only suggests.

The registry is keyed by check ``name``; the runner consults it
after a check returns a result with ``auto_fixable=True``. If
``--fix`` was passed, the runner invokes the registered function;
otherwise it's listed as a "would auto-fix" in the report.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

from cortex_doctor._base import FixResult, time_check
from cortex_doctor.constants import (
    EXPECTED_WORKSPACE_DIRS, workspace_root,
)


# A fixer takes no args and returns a FixResult; it captures the
# check name in its closure.
Fixer = Callable[[], FixResult]


def _fix_workspace_root() -> FixResult:
    root = workspace_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return FixResult(
            name="workspace-root", applied=False,
            summary=f"failed to create {root}",
            detail=f"{type(e).__name__}: {e}",
        )
    return FixResult(
        name="workspace-root", applied=True,
        summary=f"created workspace at {root}",
    )


def _make_subdir_fixer(subdir: str) -> Fixer:
    def fixer() -> FixResult:
        target = workspace_root() / subdir
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return FixResult(
                name=f"workspace-dir:{subdir}", applied=False,
                summary=f"failed to create workspace/{subdir}/",
                detail=f"{type(e).__name__}: {e}",
            )
        return FixResult(
            name=f"workspace-dir:{subdir}", applied=True,
            summary=f"created workspace/{subdir}/",
        )
    return fixer


# Minimal, forward-compatible audit_log schema. The "real" schema
# lives in packages/audit/src/cortex_audit/schema/audit.sql; we
# duplicate enough of it here that the empty-init is a working
# database (the audit writer's first ``execute`` will run its own
# CREATE TABLE IF NOT EXISTS anyway, so this is just a safe seed).
_AUDIT_SEED_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schema_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _fix_audit_db_init() -> FixResult:
    """Create an empty audit DB. Only if absent — never overwrites."""
    db = workspace_root() / "audit.sqlite"
    if db.exists():
        return FixResult(
            name="audit-db-present", applied=False,
            summary=f"audit DB already exists at {db}; refusing to "
                    "overwrite",
        )
    try:
        db.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db) as conn:
            conn.executescript(_AUDIT_SEED_SQL)
    except (OSError, sqlite3.Error) as e:
        return FixResult(
            name="audit-db-present", applied=False,
            summary=f"failed to initialize audit DB at {db}",
            detail=f"{type(e).__name__}: {e}",
        )
    return FixResult(
        name="audit-db-present", applied=True,
        summary=f"initialized empty audit DB at {db}",
    )


def _build_registry() -> dict[str, Fixer]:
    """Map check name → fixer. Built lazily so changes to the
    constants list propagate without code edits here."""
    reg: dict[str, Fixer] = {
        "workspace-root": time_check(_fix_workspace_root),
        "audit-db-present": time_check(_fix_audit_db_init),
    }
    for subdir in EXPECTED_WORKSPACE_DIRS:
        reg[f"workspace-dir:{subdir}"] = time_check(
            _make_subdir_fixer(subdir),
        )
    return reg


REGISTRY: dict[str, Fixer] = _build_registry()


def has_fix(check_name: str) -> bool:
    """Public predicate the runner uses to mark CheckResults with
    ``auto_fixable=True`` after the fact, in case the check forgot."""
    return check_name in REGISTRY


def apply_fix(check_name: str) -> FixResult:
    """Run the fixer for ``check_name``. Returns a :class:`FixResult`
    even on failure — never raises (the runner wraps all of this
    in a try/except too, belt-and-suspenders)."""
    if check_name not in REGISTRY:
        return FixResult(
            name=check_name, applied=False,
            summary="no auto-fix registered for this check",
        )
    try:
        return REGISTRY[check_name]()
    except Exception as e:  # noqa: BLE001
        return FixResult(
            name=check_name, applied=False,
            summary="fixer raised",
            detail=f"{type(e).__name__}: {e}",
        )


__all__ = ["REGISTRY", "has_fix", "apply_fix"]
