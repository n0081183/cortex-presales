"""Runner — orchestrates checks, fixes, and event log emission.

Single public function :func:`run`. The CLI parses argv, calls
``run(opts)`` and renders the returned :class:`DoctorReport`. Tests
can do the same without subprocess overhead.

Order:
  1. Open the event log (file or stderr, depending on opts).
  2. Emit ``run_start``.
  3. For each check module in :func:`all_check_modules`:
       - Build its check callables (artifact checks consult
         ``opts.diagnose``).
       - Run each; emit ``check_complete``; collect the
         :class:`CheckResult`.
  4. Mark ``auto_fixable=True`` post-hoc on any result that has a
     registered fixer but didn't claim auto-fixability itself.
  5. If ``opts.fix`` is set, walk results in order and invoke
     ``apply_fix(name)`` for each ``auto_fixable`` non-OK result;
     emit ``fix_complete``; collect :class:`FixResult` records.
  6. Build the :class:`DoctorReport`, emit ``run_complete``,
     return.

The runner intentionally does no I/O after the fixes step. Report
rendering happens in the CLI so test code can render in whatever
form it wants.
"""
from __future__ import annotations

import platform
import time
from dataclasses import dataclass
from pathlib import Path

from cortex_doctor._base import (
    CheckResult, DoctorReport, Severity, utc_now_iso,
)
from cortex_doctor.checks import all_check_modules
from cortex_doctor.constants import workspace_root
from cortex_doctor.fix import REGISTRY as FIX_REGISTRY, apply_fix
from cortex_doctor.logging import open_event_log


@dataclass
class RunOptions:
    """Knobs the runner accepts. Defaults match a plain ``cortex-doctor``
    invocation with no flags."""
    verbose: bool = False
    diagnose: bool = False
    fix: bool = False
    log_file: Path | None = None
    log_format_json: bool = False
    argv: list[str] | None = None


def run(opts: RunOptions | None = None) -> DoctorReport:
    """Execute one doctor run and return the assembled report.

    Safe to call from any context: tests, library code, the CLI.
    Side effects are contained to the event log (file or stderr)
    and — only if ``opts.fix`` — the workspace dir.
    """
    opts = opts or RunOptions()
    started = utc_now_iso()
    wall_start = time.perf_counter()
    hostname = platform.node()

    results: list[CheckResult] = []
    fixes: list = []

    with open_event_log(
        opts.log_file,
        default_stderr=opts.log_format_json,
        enabled=True,
    ) as log:
        log.run_start(hostname=hostname, args=opts.argv or [])

        for module in all_check_modules():
            # Module's ``checks`` accepts ``diagnose`` only on the
            # artifacts module (we duck-type it).
            try:
                check_fns = module.checks(diagnose=opts.diagnose)  # type: ignore[call-arg]
            except TypeError:
                check_fns = module.checks()
            for check_fn in check_fns:
                try:
                    result = check_fn()
                except Exception as e:  # noqa: BLE001
                    # A check raising is itself an ERROR but never
                    # aborts the run — we want the full report.
                    result = CheckResult(
                        name=getattr(check_fn, "__name__", "unknown"),
                        category=module.__name__.rsplit(".", 1)[-1],
                        severity=Severity.ERROR,
                        summary="check raised an exception",
                        detail=f"{type(e).__name__}: {e}",
                    )
                # Post-hoc: if a fix exists but the check didn't
                # declare ``auto_fixable``, set it for the renderer.
                if (
                    not result.auto_fixable
                    and result.name in FIX_REGISTRY
                    and result.severity in (
                        Severity.WARN, Severity.ERROR,
                    )
                ):
                    result = _replace(result, auto_fixable=True)
                results.append(result)
                log.check_complete(result)

        if opts.fix:
            fixes = _apply_safe_fixes(results, log)
            # After fixes, OPTIONALLY: re-run only the checks whose
            # fixes ran, to confirm the green state. Out of scope
            # here — the user can re-run cortex-doctor in a tight
            # loop. We do attach a note in the report instead.

        finished = utc_now_iso()
        report = DoctorReport(
            started_at=started, finished_at=finished,
            hostname=hostname,
            workspace=str(workspace_root()),
            results=results, fixes=fixes,
        )
        duration_ms = int((time.perf_counter() - wall_start) * 1000)
        log.run_complete(report, duration_ms=duration_ms)
        return report


def _apply_safe_fixes(results: list[CheckResult], log) -> list:
    """Walk results once; for each WARN/ERROR with a registered
    fixer, invoke and record the outcome. Order preserved so the
    report's fixes section reads top-to-bottom matching the
    checks section."""
    fixes = []
    for r in results:
        if not r.auto_fixable:
            continue
        if r.severity not in (Severity.WARN, Severity.ERROR):
            continue
        f = apply_fix(r.name)
        fixes.append(f)
        log.fix_complete(f)
    return fixes


def _replace(r: CheckResult, **changes) -> CheckResult:
    """Frozen-dataclass replace helper."""
    return CheckResult(
        name=changes.get("name", r.name),
        category=changes.get("category", r.category),
        severity=changes.get("severity", r.severity),
        summary=changes.get("summary", r.summary),
        detail=changes.get("detail", r.detail),
        fix_hint=changes.get("fix_hint", r.fix_hint),
        auto_fixable=changes.get("auto_fixable", r.auto_fixable),
        elapsed_ms=changes.get("elapsed_ms", r.elapsed_ms),
    )


__all__ = ["RunOptions", "run"]
