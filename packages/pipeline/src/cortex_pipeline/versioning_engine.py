"""Wave C: engine version detection for replay invariants.

Resolution order:
  1. CORTEX_ENGINE_VERSION env var (CI / Docker injection)
  2. git rev-parse HEAD in the repo root (dev tree)
  3. importlib.metadata.version("cortex-pipeline") (installed package)
  4. "unknown"

Cached on first call. The value is emitted by the orchestrator as a
"run_meta" audit row at the start of every verify run, so any past
audit row can be replayed against any current engine and the
expected vs. actual stability can be assessed.
"""
from __future__ import annotations

import functools
import os
import shutil
import subprocess
from pathlib import Path


@functools.cache
def engine_version() -> str:
    """Return a string identifying the running engine.

    Format: short git SHA (12 chars) when available, else a package
    version, else 'unknown'. Suffixed with '-dirty' when the working
    tree has uncommitted changes.
    """
    env = os.environ.get("CORTEX_ENGINE_VERSION")
    if env:
        return env.strip()[:64]

    sha = _git_sha()
    if sha:
        suffix = "-dirty" if _git_dirty() else ""
        return f"{sha}{suffix}"

    pv = _package_version()
    if pv:
        return f"pkg:{pv}"

    return "unknown"


def _repo_root() -> Path | None:
    here = Path(__file__).resolve()
    # packages/pipeline/src/cortex_pipeline/versioning_engine.py
    # parents[4] is the repo root in the dev tree.
    candidate = here.parents[4] if len(here.parents) >= 5 else None
    if candidate and (candidate / ".git").exists():
        return candidate
    return None


def _git_sha() -> str | None:
    root = _repo_root()
    if root is None:
        return None
    git = shutil.which("git")
    if git is None:
        return None
    try:
        out = subprocess.run(
            [git, "rev-parse", "--short=12", "HEAD"],
            capture_output=True, text=True, timeout=2, cwd=str(root),
        )
        if out.returncode == 0:
            return out.stdout.strip() or None
    except (subprocess.SubprocessError, OSError):
        pass
    return None


def _git_dirty() -> bool:
    root = _repo_root()
    git = shutil.which("git")
    if root is None or git is None:
        return False
    try:
        out = subprocess.run(
            [git, "status", "--porcelain"],
            capture_output=True, text=True, timeout=2, cwd=str(root),
        )
        return bool(out.returncode == 0 and out.stdout.strip())
    except (subprocess.SubprocessError, OSError):
        return False


def _package_version() -> str | None:
    try:
        from importlib.metadata import PackageNotFoundError, version
    except ImportError:
        return None
    try:
        return version("cortex-pipeline")
    except PackageNotFoundError:
        return None
