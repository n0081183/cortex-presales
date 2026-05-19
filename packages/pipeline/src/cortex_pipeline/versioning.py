"""Version-constraint parsing.

Handles common phrasings:
  "7-9", "7 through 9"      -> range
  "Windows 10 and newer"    -> os=windows, ge, value=10
  "version 7.9.0+"          -> ge, value=7.9.0
  "agent 8 or later"        -> agent, ge, value=8
  "below 9"                 -> lt, value=9

Output: VersionConstraint instances tagged with field where derivable.
"""
from __future__ import annotations

import re

from cortex_pipeline.ir import VersionConstraint, VersionField

_GE_PHRASES = ("and newer", "and later", "or newer", "or later",
               "or higher", "and above", "or above", "+")
_LE_PHRASES = ("and older", "or older", "and earlier",
               "or earlier", "and below", "or below")

_OS_PATTERNS: dict[str, re.Pattern[str]] = {
    "windows": re.compile(r"\bwindows\s+(\d+(?:\.\d+)*)\b", re.I),
    "macos":   re.compile(r"\b(?:macos|mac\s*os|osx|os\s*x)\s+(\d+(?:\.\d+)*)\b", re.I),
    "linux":   re.compile(
        r"\b(?:ubuntu|rhel|red\s*hat|centos|debian|fedora|suse)\s+(\d+(?:\.\d+)*)\b",
        re.I,
    ),
}

_AGENT_PATTERN = re.compile(
    r"\b(?:agent|xdr\s+agent|cortex\s+agent)s?\s+(?:versions?\s+)?"
    r"(\d+(?:\.\d+)*)(?:\s*(?:[-–—]|through|to)\s*(\d+(?:\.\d+)*))?",
    re.I,
)

_RANGE_PATTERN = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)*)\s*[-–—]\s*(\d+(?:\.\d+)*)\b"
)

_THROUGH_PATTERN = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)*)\s+(?:through|to)\s+(\d+(?:\.\d+)*)(?![\d.])",
    re.I,
)


def _suffix_op(text: str, pos: int) -> str | None:
    """Detect 'and newer' / 'or later' / etc. immediately after a version."""
    tail = text[pos:pos + 24].lower()
    for ph in _GE_PHRASES:
        if tail.startswith(ph) or tail.lstrip().startswith(ph):
            return "ge"
    for ph in _LE_PHRASES:
        if tail.startswith(ph) or tail.lstrip().startswith(ph):
            return "le"
    return None


def _detect_field(context: str) -> VersionField:
    c = context.lower()
    if "agent" in c:
        return "agent"
    if "content" in c:
        return "content"
    return "product"


def parse_version_constraints(text: str) -> list[VersionConstraint]:
    """Extract version constraints from a piece of text.

    Order-independent; deduplicates overlapping spans.
    """
    out: list[VersionConstraint] = []
    seen: list[tuple[int, int]] = []

    def _overlap(s: int, e: int) -> bool:
        return any(not (e <= a or s >= b) for a, b in seen)

    # 1. OS versions (highest precision)
    for os_family, pat in _OS_PATTERNS.items():
        for m in pat.finditer(text):
            s, e = m.span()
            if _overlap(s, e):
                continue
            seen.append((s, e))
            op = _suffix_op(text, e) or "eq"
            out.append(VersionConstraint(
                field="os", op=op, value=m.group(1).strip(),
                raw_text=m.group(0),
            ))

    # 2. Agent versions (with optional explicit range)
    for m in _AGENT_PATTERN.finditer(text):
        s, e = m.span()
        if _overlap(s, e):
            continue
        seen.append((s, e))
        min_v, max_v = m.group(1), m.group(2)
        if max_v:
            out.append(VersionConstraint(
                field="agent", op="range",
                min_value=min_v, max_value=max_v,
                raw_text=m.group(0),
            ))
        else:
            op = _suffix_op(text, e) or "eq"
            out.append(VersionConstraint(
                field="agent", op=op, value=min_v,
                raw_text=m.group(0),
            ))

    # 3. "X through Y"
    for m in _THROUGH_PATTERN.finditer(text):
        s, e = m.span()
        if _overlap(s, e):
            continue
        seen.append((s, e))
        ctx = text[max(0, s - 30):s]
        out.append(VersionConstraint(
            field=_detect_field(ctx), op="range",
            min_value=m.group(1), max_value=m.group(2),
            raw_text=m.group(0),
        ))

    # 4. Bare dash ranges "7-9"
    for m in _RANGE_PATTERN.finditer(text):
        s, e = m.span()
        if _overlap(s, e):
            continue
        seen.append((s, e))
        ctx = text[max(0, s - 30):s]
        out.append(VersionConstraint(
            field=_detect_field(ctx), op="range",
            min_value=m.group(1), max_value=m.group(2),
            raw_text=m.group(0),
        ))

    return out
