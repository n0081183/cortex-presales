"""Core data types for cortex-doctor.

Three concepts:

  :class:`Severity`
      An ordered enum (``OK < INFO < WARN < ERROR``) used to express
      the outcome of a single check and aggregated across all
      checks to compute overall :attr:`DoctorReport.status`.

  :class:`CheckResult`
      Pure-data record produced by every check. Serializable to JSON
      so the structured event log and ``--json`` output use the same
      representation as in-memory state.

  :class:`DoctorReport`
      Aggregate of all :class:`CheckResult` instances from one run,
      plus run-level metadata (timestamps, hostname, args).

Why pure-data records (and not Check subclasses producing them)?
The runner has to (a) emit a JSONL event for each result, (b) hand
the same result to report.py for rendering, and (c) optionally look
up an auto-fix by ``name``. Keeping the result data-only and pushing
auto-fix into a separate registry keeps each piece testable in
isolation. See ``cortex_doctor.fix`` for the fix registry.
"""
from __future__ import annotations

import enum
import json
import socket
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


class Severity(str, enum.Enum):
    """Outcome of a check. Ordered: OK < INFO < WARN < ERROR.

    Inherits from ``str`` so JSON-serializing a CheckResult dict
    yields the natural string form ("ok", "warn", ...) without an
    encoder hook. Comparison via :meth:`rank` (we don't reuse
    ``Enum.__lt__`` because str-Enum doesn't define it).
    """
    OK = "ok"
    INFO = "info"
    WARN = "warn"
    ERROR = "error"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]


_SEVERITY_RANK = {
    Severity.OK: 0,
    Severity.INFO: 1,
    Severity.WARN: 2,
    Severity.ERROR: 3,
}


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a single check.

    :param name: stable identifier (kebab-case), e.g. ``"python-version"``.
                 Used as the lookup key for auto-fix functions.
    :param category: grouping for the report, e.g. ``"environment"``.
    :param severity: see :class:`Severity`.
    :param summary: one-line result text shown next to the check name.
    :param detail: optional multi-line context (paths, version strings,
                   exception messages). Only shown in verbose mode.
    :param fix_hint: human-readable suggestion, shown when severity
                     is WARN or ERROR.
    :param auto_fixable: True iff there's a registered auto-fix for
                         this check name. The runner sets this; checks
                         themselves don't need to know.
    :param elapsed_ms: wall-clock time the check took, for the JSONL
                       log and timing summary.
    """
    name: str
    category: str
    severity: Severity
    summary: str
    detail: str | None = None
    fix_hint: str | None = None
    auto_fixable: bool = False
    elapsed_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass(frozen=True)
class FixResult:
    """Outcome of applying a single auto-fix.

    Mirrors :class:`CheckResult` shape so the report and event log
    can render them uniformly.
    """
    name: str
    applied: bool
    summary: str
    detail: str | None = None
    elapsed_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DoctorReport:
    """The complete output of one ``cortex-doctor`` run."""
    started_at: str
    finished_at: str
    hostname: str
    workspace: str | None
    results: list[CheckResult] = field(default_factory=list)
    fixes: list[FixResult] = field(default_factory=list)

    # ── derived properties ───────────────────────────────────

    @property
    def status(self) -> str:
        """``"ready"`` if all OK/INFO, ``"degraded"`` if any WARN
        (and no ERROR), ``"blocked"`` if any ERROR."""
        if any(r.severity == Severity.ERROR for r in self.results):
            return "blocked"
        if any(r.severity == Severity.WARN for r in self.results):
            return "degraded"
        return "ready"

    @property
    def is_ready(self) -> bool:
        """True when no check returned ERROR. Degraded counts as ready —
        the system can start, just with reduced capability."""
        return self.status != "blocked"

    @property
    def exit_code(self) -> int:
        """Mapping suitable for ``sys.exit``: 0 ready/degraded, 1 blocked."""
        return 0 if self.is_ready else 1

    def counts(self) -> dict[str, int]:
        """Severity histogram, useful for the trailing summary line."""
        out = {s.value: 0 for s in Severity}
        for r in self.results:
            out[r.severity.value] += 1
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "hostname": self.hostname,
            "workspace": self.workspace,
            "status": self.status,
            "counts": self.counts(),
            "results": [r.to_dict() for r in self.results],
            "fixes": [f.to_dict() for f in self.fixes],
        }


# ── helpers for check authors ──────────────────────────────────


def utc_now_iso() -> str:
    """Stable ISO-8601 UTC timestamp with seconds precision.

    Microseconds-on-by-default would make the JSONL log noisy and
    snapshots brittle. Tests assert on the string shape via
    ``startswith`` so this format is contract-stable."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _Timer:
    """Tiny context manager: ``with _Timer() as t: ...`` then ``t.ms``."""

    __slots__ = ("_start", "ms")

    def __enter__(self) -> "_Timer":
        self._start = time.perf_counter()
        self.ms = 0
        return self

    def __exit__(self, *_exc) -> None:
        self.ms = int((time.perf_counter() - self._start) * 1000)


def time_check(fn):
    """Decorator that wraps a check function so the returned
    CheckResult carries an accurate ``elapsed_ms`` without each check
    having to manage timing itself.

    Compatible with checks that take no args and return a
    :class:`CheckResult`."""
    def wrapper(*args, **kwargs):
        with _Timer() as t:
            result = fn(*args, **kwargs)
        if isinstance(result, CheckResult):
            return CheckResult(
                name=result.name, category=result.category,
                severity=result.severity, summary=result.summary,
                detail=result.detail, fix_hint=result.fix_hint,
                auto_fixable=result.auto_fixable, elapsed_ms=t.ms,
            )
        return result
    return wrapper


def port_is_free(host: str, port: int, timeout: float = 0.5) -> bool:
    """Best-effort: try to bind ``(host, port)``. Returns True if the
    OS lets us bind. The socket is closed immediately. Used by the
    ports check; isolated here so tests can mock it cleanly."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


__all__ = [
    "Severity",
    "CheckResult",
    "FixResult",
    "DoctorReport",
    "utc_now_iso",
    "time_check",
    "port_is_free",
]
