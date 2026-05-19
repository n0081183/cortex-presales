"""Report renderers.

Two output formats:

  * **Human** — grouped by category, color where the terminal
    supports it, with a compact final summary line.
  * **JSON** — full :meth:`DoctorReport.to_dict` for CI.

ANSI color is gated on ``stdout.isatty()`` AND ``NO_COLOR`` not
being set (https://no-color.org/). Both renderers are pure
functions of the report — no I/O of their own — so tests can
assert against returned strings.
"""
from __future__ import annotations

import json
import os
import sys
from typing import IO

from cortex_doctor._base import CheckResult, DoctorReport, Severity


# ── color handling ─────────────────────────────────────────────


def _supports_color(stream: IO[str]) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("CORTEX_DOCTOR_FORCE_COLOR"):
        return True
    return bool(getattr(stream, "isatty", lambda: False)())


# Severity → ANSI color (bright cyan/yellow/red). Keep the palette
# small; we don't theme arbitrary spans.
_COLORS = {
    Severity.OK:    "\x1b[32m",   # green
    Severity.INFO:  "\x1b[36m",   # cyan
    Severity.WARN:  "\x1b[33m",   # yellow
    Severity.ERROR: "\x1b[31m",   # red
}
_DIM = "\x1b[2m"
_BOLD = "\x1b[1m"
_RESET = "\x1b[0m"


def _wrap(color: str, text: str, enabled: bool) -> str:
    return f"{color}{text}{_RESET}" if enabled else text


# Severity → glyph. Stays inside ASCII so it works on Windows
# consoles without Unicode escaping.
_GLYPHS = {
    Severity.OK:    "[ok]",
    Severity.INFO:  "[ ?]",
    Severity.WARN:  "[ !]",
    Severity.ERROR: "[XX]",
}


# ── human renderer ─────────────────────────────────────────────


def render_human(
    report: DoctorReport, *, verbose: bool, color: bool,
) -> str:
    """Render the human-readable report.

    ``verbose`` shows OK checks in addition to non-OK ones. The
    default is to hide OK/INFO rows so the output draws attention
    to what needs the user's attention; ``-v`` flips that.
    """
    lines: list[str] = []

    # Header
    lines.append(_wrap(
        _BOLD, "cortex-doctor — readiness report", color,
    ))
    lines.append(_wrap(_DIM, f"  host:      {report.hostname}", color))
    lines.append(_wrap(
        _DIM, f"  workspace: {report.workspace or '(unresolved)'}",
        color,
    ))
    lines.append(_wrap(
        _DIM, f"  started:   {report.started_at}", color,
    ))
    lines.append(_wrap(
        _DIM, f"  finished:  {report.finished_at}", color,
    ))
    lines.append("")

    # Group by category preserving the order they appeared in.
    seen: list[str] = []
    by_cat: dict[str, list[CheckResult]] = {}
    for r in report.results:
        if r.category not in by_cat:
            by_cat[r.category] = []
            seen.append(r.category)
        by_cat[r.category].append(r)

    for cat in seen:
        rows = by_cat[cat]
        # Show category header only if any row in it is interesting,
        # OR if verbose. Keeps the default short.
        interesting = [
            r for r in rows
            if r.severity != Severity.OK or verbose
        ]
        if not interesting:
            continue
        lines.append(_wrap(_BOLD, f"  {cat}", color))
        for r in interesting:
            glyph = _wrap(
                _COLORS.get(r.severity, ""),
                _GLYPHS[r.severity], color,
            )
            line = f"    {glyph}  {r.name:<32}  {r.summary}"
            lines.append(line)
            if verbose and r.detail:
                for dl in r.detail.splitlines():
                    lines.append(_wrap(_DIM, f"        {dl}", color))
            if r.fix_hint and r.severity in (
                Severity.WARN, Severity.ERROR,
            ):
                lines.append(_wrap(
                    _DIM, f"        hint: {r.fix_hint}", color,
                ))
            if r.auto_fixable and r.severity in (
                Severity.WARN, Severity.ERROR,
            ):
                lines.append(_wrap(
                    _DIM,
                    "        auto-fix available — run with --fix",
                    color,
                ))
        lines.append("")

    # Fix section (if any)
    if report.fixes:
        lines.append(_wrap(_BOLD, "  auto-fixes applied", color))
        for f in report.fixes:
            marker = "✓" if f.applied else "✗"
            color_code = _COLORS[Severity.OK] if f.applied \
                else _COLORS[Severity.ERROR]
            line = (
                f"    {_wrap(color_code, marker, color)}  "
                f"{f.name:<32}  {f.summary}"
            )
            lines.append(line)
        lines.append("")

    # Summary
    counts = report.counts()
    status_color = {
        "ready": _COLORS[Severity.OK],
        "degraded": _COLORS[Severity.WARN],
        "blocked": _COLORS[Severity.ERROR],
    }[report.status]
    summary = (
        f"{_wrap(status_color, report.status.upper(), color)}  "
        f"{counts['ok']} OK · {counts['info']} info · "
        f"{counts['warn']} warn · {counts['error']} error"
    )
    lines.append(summary)
    if report.status == "blocked":
        lines.append(_wrap(
            _DIM,
            "Re-run with --fix to apply safe auto-fixes, or address "
            "the errors above and try again.",
            color,
        ))
    return "\n".join(lines) + "\n"


# ── JSON renderer ─────────────────────────────────────────────


def render_json(report: DoctorReport) -> str:
    """Compact-but-readable JSON. ``indent=2`` because the primary
    consumer is a human reading CI logs; machine readers don't
    care about whitespace."""
    return json.dumps(report.to_dict(), indent=2, default=str) + "\n"


__all__ = ["render_human", "render_json", "_supports_color"]
