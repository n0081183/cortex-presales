"""Environment checks: OS, architecture, Python interpreter.

These are read-only: they observe the running process and the host.
No file I/O, no network, no auto-fixes — there's nothing safe to
auto-fix at this layer (we can't upgrade Python from a script).
"""
from __future__ import annotations

import platform
import sys

from cortex_doctor._base import CheckResult, Severity, time_check
from cortex_doctor.constants import MIN_PYTHON


@time_check
def check_operating_system() -> CheckResult:
    """Identify the OS. Linux/macOS/Windows are all supported; we
    note WSL specially because some path behaviors differ from
    pure-Linux (e.g. file watchers on /mnt/c are slow)."""
    system = platform.system()
    release = platform.release()
    if system == "Linux":
        # Detect WSL by checking /proc/version for "microsoft"
        try:
            with open("/proc/version", encoding="utf-8") as f:
                ver = f.read().lower()
        except OSError:
            ver = ""
        if "microsoft" in ver:
            return CheckResult(
                name="os", category="environment",
                severity=Severity.INFO,
                summary=f"Linux on WSL ({release})",
                detail=(
                    "Some file-watcher behavior on /mnt/c is slower "
                    "than native Linux; mount your repo on a wsl ext4 "
                    "volume for best dev-loop speed."
                ),
            )
        return CheckResult(
            name="os", category="environment",
            severity=Severity.OK,
            summary=f"Linux ({release})",
        )
    if system == "Darwin":
        return CheckResult(
            name="os", category="environment",
            severity=Severity.OK,
            summary=f"macOS ({release})",
        )
    if system == "Windows":
        return CheckResult(
            name="os", category="environment",
            severity=Severity.INFO,
            summary=f"Windows ({release})",
            detail=(
                "Native Windows is supported but less heavily tested. "
                "For dev work consider WSL2; see the README."
            ),
        )
    # Anything else (FreeBSD, Solaris, ...) — we don't refuse to run,
    # but warn that we can't promise correctness.
    return CheckResult(
        name="os", category="environment",
        severity=Severity.WARN,
        summary=f"Unrecognized OS: {system}",
        fix_hint="Linux, macOS, or Windows is recommended.",
    )


@time_check
def check_architecture() -> CheckResult:
    """Identify the CPU architecture. We don't refuse any arch — the
    pure-Python pipeline runs anywhere — but we record it for the
    report so a "works on my machine" bug is easier to debug."""
    machine = platform.machine().lower()
    # Normalize the most common names. arm64 == aarch64 on different
    # platforms; x86_64 == amd64. The mapping is here so the JSONL
    # log is consistent regardless of platform reporting differences.
    normalized = {
        "amd64": "x86_64", "x86_64": "x86_64",
        "arm64": "arm64", "aarch64": "arm64",
        "armv7l": "armv7", "i386": "x86",
        "i686": "x86",
    }.get(machine, machine)
    note = ""
    if normalized == "arm64" and platform.system() == "Darwin":
        note = "Apple Silicon"
    return CheckResult(
        name="architecture", category="environment",
        severity=Severity.INFO,
        summary=f"{normalized}" + (f" ({note})" if note else ""),
    )


@time_check
def check_python_version() -> CheckResult:
    """Required: Python >= MIN_PYTHON. Anything less is ERROR — the
    runtime uses 3.11 features like ``X | Y`` unions on dataclass
    fields and ``StrEnum`` and would fail to import on older
    interpreters."""
    major, minor = sys.version_info[:2]
    impl = platform.python_implementation()
    full = sys.version.split()[0]
    if (major, minor) < MIN_PYTHON:
        req = ".".join(map(str, MIN_PYTHON))
        return CheckResult(
            name="python-version", category="environment",
            severity=Severity.ERROR,
            summary=(
                f"Python {full} ({impl}) — requires {req}+"
            ),
            fix_hint=(
                f"Install Python {req}+ via your platform's package "
                "manager, pyenv, or asdf, then re-run."
            ),
        )
    return CheckResult(
        name="python-version", category="environment",
        severity=Severity.OK,
        summary=f"Python {full} ({impl})",
    )


@time_check
def check_python_executable() -> CheckResult:
    """Informational: the path to the current interpreter. Helps
    debug "I installed deps but they're not found" mistakes (where
    pip used a different interpreter than the one running the
    doctor)."""
    return CheckResult(
        name="python-executable", category="environment",
        severity=Severity.INFO,
        summary=sys.executable,
        detail=(
            "If you see ModuleNotFoundError for already-installed "
            "packages, your pip and your python may not match. Use "
            "`python -m pip install ...` to be sure."
        ),
    )


def checks():
    """Returns the list of environment-layer check callables."""
    return [
        check_operating_system,
        check_architecture,
        check_python_version,
        check_python_executable,
    ]
