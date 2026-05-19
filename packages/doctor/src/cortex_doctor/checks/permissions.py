"""Permission checks beyond the workspace dir.

We probe write access to a couple of additional locations that
matter:

  * ``./tmp`` for the test runner (pytest puts its cache there in
    some configurations).
  * The temp directory pytest+httpx use for spool files.

Both are non-critical (WARN, not ERROR) — the user can usually work
around with ``$TMPDIR``.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from cortex_doctor._base import CheckResult, Severity, time_check


@time_check
def check_tmp_writable() -> CheckResult:
    """Verify the system temp dir is writable.

    Mostly catches misconfigured containers where /tmp is read-only.
    Some pytest plugins, file uploads, and subprocess pipelines
    spool through tempfile so a read-only /tmp is a surprise."""
    tmp_root = Path(tempfile.gettempdir())
    try:
        with tempfile.NamedTemporaryFile(
            prefix="doctor-tmp-probe-", delete=True,
        ) as f:
            f.write(b"ok")
    except OSError as e:
        return CheckResult(
            name="tmp-writable", category="permissions",
            severity=Severity.WARN,
            summary=f"system temp dir not writable: {tmp_root}",
            detail=f"{type(e).__name__}: {e}",
            fix_hint="Set $TMPDIR to a writable path.",
        )
    return CheckResult(
        name="tmp-writable", category="permissions",
        severity=Severity.OK,
        summary=f"system temp dir writable ({tmp_root})",
    )


@time_check
def check_cwd_readable() -> CheckResult:
    """Sanity-check the current working directory is readable.

    Running ``cortex-doctor`` from a directory the process can't read
    breaks a lot of relative-path assumptions in the rest of the
    pipeline. This catches the most obvious version of that bug."""
    cwd = Path.cwd()
    if not os.access(cwd, os.R_OK):
        return CheckResult(
            name="cwd-readable", category="permissions",
            severity=Severity.ERROR,
            summary=f"cwd is not readable: {cwd}",
            fix_hint="`cd` to a directory you own and re-run.",
        )
    return CheckResult(
        name="cwd-readable", category="permissions",
        severity=Severity.OK,
        summary=f"cwd readable: {cwd}",
    )


def checks():
    return [check_tmp_writable, check_cwd_readable]
