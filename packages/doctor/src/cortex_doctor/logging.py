"""Structured event log (JSONL).

Every interesting moment in a doctor run emits one JSON object on
its own line. Consumers can ``grep | jq`` for events of a kind;
machine integrations parse the whole stream.

Event kinds:

  ``run_start``
      ``{ts, event, hostname, args}``
  ``check_complete``
      ``{ts, event, name, category, severity, summary, elapsed_ms}``
  ``fix_complete``
      ``{ts, event, name, applied, summary, elapsed_ms}``
  ``run_complete``
      ``{ts, event, status, counts: {ok, info, warn, error},
        duration_ms}``

The log can target a file path (``--log-file``) OR stderr (default
when ``--log-format=json``). Stdout is reserved for the human
report so a user piping ``cortex-doctor | less`` sees a clean
report and the log goes to stderr alongside it.
"""
from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

from cortex_doctor._base import (
    CheckResult, DoctorReport, FixResult, utc_now_iso,
)


class EventLog:
    """Append-only JSONL writer.

    Holds a reference to a file-like ``write_to`` and serializes
    events to it. Designed to be cheap to call from anywhere in
    the codebase — no buffering complexity, no thread guards
    (doctor is single-threaded).
    """

    def __init__(self, write_to: IO[str], enabled: bool = True):
        self._fp = write_to
        self._enabled = enabled

    def emit(self, event: str, **payload: Any) -> None:
        if not self._enabled:
            return
        record = {"ts": utc_now_iso(), "event": event}
        record.update(payload)
        try:
            self._fp.write(json.dumps(record, default=str) + "\n")
            self._fp.flush()
        except (OSError, ValueError):
            # If the sink died (e.g. /dev/full), don't crash the
            # doctor — its primary job is the human report.
            self._enabled = False

    # ── convenience emitters ───────────────────────────────────

    def run_start(self, hostname: str, args: list[str]) -> None:
        self.emit("run_start", hostname=hostname, args=args)

    def check_complete(self, r: CheckResult) -> None:
        self.emit(
            "check_complete",
            name=r.name, category=r.category,
            severity=r.severity.value, summary=r.summary,
            elapsed_ms=r.elapsed_ms,
        )

    def fix_complete(self, f: FixResult) -> None:
        self.emit(
            "fix_complete",
            name=f.name, applied=f.applied,
            summary=f.summary, elapsed_ms=f.elapsed_ms,
        )

    def run_complete(
        self, report: DoctorReport, duration_ms: int,
    ) -> None:
        self.emit(
            "run_complete",
            status=report.status,
            counts=report.counts(),
            duration_ms=duration_ms,
        )


@contextmanager
def open_event_log(
    log_file: Path | None, *, default_stderr: bool, enabled: bool,
):
    """Context manager that yields an :class:`EventLog` writing to
    either a file or stderr.

    ``log_file`` wins if set. Otherwise, if ``default_stderr`` is
    True (json log mode), we write to stderr. If neither, the log
    is no-op (``enabled=False``) — useful for "just give me the
    human report" runs.
    """
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        f = open(log_file, "a", encoding="utf-8")
        try:
            yield EventLog(f, enabled=enabled)
        finally:
            f.close()
        return
    if default_stderr:
        yield EventLog(sys.stderr, enabled=enabled)
        return
    # No-op sink: doesn't write anywhere but keeps the API uniform.
    yield EventLog(sys.stderr, enabled=False)


__all__ = ["EventLog", "open_event_log"]
