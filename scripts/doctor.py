"""Compatibility shim.

The original ``scripts/doctor.py`` was a single-file diagnostic. As
of the startup/bootstrap/diagnostics overhaul it's been replaced by
the structured :mod:`cortex_doctor` package in
``packages/doctor/``.

This shim preserves the old CLI path so docs, CI jobs, and muscle
memory ("python scripts/doctor.py") keep working — it just forwards
to ``python -m cortex_doctor``. New invocations should use the
``cortex-doctor`` console script directly.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _bootstrap_path() -> None:
    """Add packages/doctor/src to sys.path so this shim works even
    when the package hasn't been pip-installed yet (which is the
    common case during initial bootstrap)."""
    here = Path(__file__).resolve()
    repo_root = here.parent.parent
    src = repo_root / "packages" / "doctor" / "src"
    if src.is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))


def main() -> int:
    _bootstrap_path()
    from cortex_doctor.cli import main as doctor_main
    return doctor_main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
