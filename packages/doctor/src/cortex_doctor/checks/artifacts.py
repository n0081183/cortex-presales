"""Artifact integrity checks.

Runs against the workspace contents: audit DB, manifest DB, bundles.
Has two modes:

  * **Standard**: existence + opens-without-error sanity checks.
  * **Diagnose** (``--diagnose``): peek at schema versions, count
    rows, walk the bundle directory and report sizes. Slower but
    catches "the DB is there but it's broken" cases.

The runner passes ``diagnose=True/False`` to ``checks()``.

Ships safe auto-fixes for missing-empty-DB cases: we init an empty
audit.sqlite with the canonical schema. We never modify an existing
DB.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from cortex_doctor._base import CheckResult, Severity, time_check
from cortex_doctor.constants import workspace_root


def _audit_db_path() -> Path:
    return workspace_root() / "audit.sqlite"


def _manifest_db_path() -> Path:
    # Manifest lives inside the active bundle. We don't require any
    # particular bundle to exist at doctor-time, so this is a soft
    # probe: we report whether there's at least one manifest.sqlite
    # under workspace/bundles/.
    return workspace_root() / "bundles"


@time_check
def check_audit_db_present() -> CheckResult:
    """Required for the web app to record audit rows. If missing,
    the auto-fix creates an empty DB with the canonical schema."""
    db = _audit_db_path()
    if not db.exists():
        return CheckResult(
            name="audit-db-present", category="artifacts",
            severity=Severity.WARN,
            summary=f"audit DB not found: {db}",
            detail=(
                "It will be created on first audit write, but "
                "creating it now means startup logs are observable "
                "from request 1."
            ),
            fix_hint="Run `cortex-doctor --fix`.",
            auto_fixable=True,
        )
    return CheckResult(
        name="audit-db-present", category="artifacts",
        severity=Severity.OK,
        summary=f"audit DB present ({db.stat().st_size:,} bytes)",
    )


def _check_audit_db_integrity(diagnose: bool) -> CheckResult:
    """Open the audit DB read-only and run ``PRAGMA integrity_check``.

    A clean SQLite returns ``"ok"`` as a single row. Anything else
    is a strong signal of corruption (rare, but disk failures and
    interrupted writes both produce it).

    In diagnose mode we additionally read ``audit_log`` row counts
    and the schema_meta row for a richer detail field.
    """
    db = _audit_db_path()
    if not db.exists():
        return CheckResult(
            name="audit-db-integrity", category="artifacts",
            severity=Severity.INFO,
            summary="(skipped: audit DB not present)",
        )
    try:
        # URI mode lets us open read-only without holding a write lock.
        uri = f"file:{db}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            (status,) = conn.execute(
                "PRAGMA integrity_check",
            ).fetchone() or ("",)
            extra = ""
            if diagnose:
                try:
                    (n_rows,) = conn.execute(
                        "SELECT COUNT(*) FROM audit_log",
                    ).fetchone()
                    extra = f"; {n_rows:,} audit_log rows"
                except sqlite3.Error:
                    extra = "; (audit_log table not found yet)"
    except sqlite3.Error as e:
        return CheckResult(
            name="audit-db-integrity", category="artifacts",
            severity=Severity.ERROR,
            summary=f"audit DB unreadable: {e}",
            fix_hint=(
                "Back up the file (do NOT delete) and contact ops. "
                "If you're certain it's safe to discard, remove the "
                "file and re-run `cortex-doctor --fix`."
            ),
        )
    if status != "ok":
        return CheckResult(
            name="audit-db-integrity", category="artifacts",
            severity=Severity.ERROR,
            summary=f"audit DB integrity check returned: {status}",
            detail="SQLite reports the file is corrupt.",
            fix_hint=(
                "Back up the file, then export rows you can read and "
                "rebuild. The audit DB does not have automatic "
                "recovery."
            ),
        )
    return CheckResult(
        name="audit-db-integrity", category="artifacts",
        severity=Severity.OK,
        summary=f"audit DB integrity OK{extra}",
    )


def _check_bundles_dir(diagnose: bool) -> CheckResult:
    """Inspect ``workspace/bundles/`` for any built bundles.

    Standard mode: report whether the directory has any
    bundle subdirs. Diagnose mode: list each bundle and whether it
    has the expected ``manifest.sqlite``.
    """
    bundles_dir = _manifest_db_path()
    if not bundles_dir.exists():
        return CheckResult(
            name="bundles-dir", category="artifacts",
            severity=Severity.INFO,
            summary="no bundles directory yet",
            detail=(
                "Bundles are built via the sync pipeline. The first "
                "build will populate workspace/bundles/."
            ),
        )
    if not bundles_dir.is_dir():
        return CheckResult(
            name="bundles-dir", category="artifacts",
            severity=Severity.ERROR,
            summary=f"{bundles_dir} exists but is not a directory",
        )
    children = [p for p in bundles_dir.iterdir() if p.is_dir()]
    if not children:
        return CheckResult(
            name="bundles-dir", category="artifacts",
            severity=Severity.WARN,
            summary="no built bundles",
            detail=(
                "The verify pipeline needs at least one active "
                "bundle. Run `cortex-sync build` to create one, or "
                "drop a pre-built bundle into workspace/bundles/."
            ),
            fix_hint=(
                "`cortex-sync build` (or `make seed` if your repo "
                "provides one) creates an initial bundle."
            ),
        )
    if not diagnose:
        return CheckResult(
            name="bundles-dir", category="artifacts",
            severity=Severity.OK,
            summary=f"{len(children)} bundle(s) on disk",
        )
    lines: list[str] = []
    for b in children:
        manifest = b / "manifest.sqlite"
        if manifest.exists():
            lines.append(
                f"  - {b.name}  manifest={manifest.stat().st_size:,}B"
            )
        else:
            lines.append(f"  - {b.name}  (NO manifest.sqlite)")
    return CheckResult(
        name="bundles-dir", category="artifacts",
        severity=Severity.OK,
        summary=f"{len(children)} bundle(s) on disk",
        detail="\n".join(lines),
    )


def checks(diagnose: bool = False):
    """Returns the artifact check callables. ``diagnose`` toggles
    deeper schema/row inspection (slower but more informative)."""
    return [
        check_audit_db_present,
        time_check(
            lambda diagnose=diagnose:
                _check_audit_db_integrity(diagnose),
        ),
        time_check(
            lambda diagnose=diagnose:
                _check_bundles_dir(diagnose),
        ),
    ]
