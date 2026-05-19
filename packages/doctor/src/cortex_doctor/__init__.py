"""``cortex_doctor`` — startup and diagnostics package.

Public API:

  :func:`run`
      One-shot entry: runs all checks, returns a
      :class:`DoctorReport`. Used by the CLI and by external code
      that wants to integrate the health probe (e.g. a
      ``/healthz``-style HTTP endpoint backed by the doctor).

  :class:`RunOptions`
      Knobs for :func:`run`.

  :class:`DoctorReport`, :class:`CheckResult`, :class:`FixResult`,
  :class:`Severity`
      Data types.

Example::

    from cortex_doctor import run, RunOptions
    report = run(RunOptions(diagnose=True))
    if not report.is_ready:
        for r in report.results:
            if r.severity.value == "error":
                print(r.name, r.summary)
"""
from cortex_doctor._base import (
    CheckResult, DoctorReport, FixResult, Severity,
)
from cortex_doctor.runner import RunOptions, run

__all__ = [
    "CheckResult",
    "DoctorReport",
    "FixResult",
    "RunOptions",
    "Severity",
    "run",
]
