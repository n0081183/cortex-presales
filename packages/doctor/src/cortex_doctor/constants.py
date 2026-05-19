"""Hard-coded expectations the doctor enforces.

These constants encode what "a healthy Cortex Presales installation"
looks like. Centralized here so a future change (e.g. bumping the
required Python version) is one edit, and so checks themselves stay
free of magic numbers.

When something here changes:
  * Bump ``MIN_PYTHON`` after the project's pyproject.toml does.
  * Bump ``REQUIRED_PACKAGES`` when a new top-level dep arrives.
  * Add to ``EXPECTED_WORKSPACE_DIRS`` when a pipeline stage starts
    writing to a new subdirectory.
"""
from __future__ import annotations

import os
from pathlib import Path


# ── Python ─────────────────────────────────────────────────────

#: Minimum supported Python ``(major, minor)``. Matches the
#: ``requires-python = ">=3.11"`` in the root pyproject.
MIN_PYTHON: tuple[int, int] = (3, 11)


# ── Required Python packages ──────────────────────────────────

#: Top-level imports the runtime expects to succeed. Importable
#: identifiers, not pip names — these are what the code actually
#: ``import``s. A missing entry here surfaces as an ERROR check
#: with a pip-install hint.
REQUIRED_PACKAGES: tuple[str, ...] = (
    "fastapi",
    "pydantic",
    "uvicorn",
    "yaml",       # pyyaml on disk, but `import yaml`
    "sqlite3",    # stdlib but worth checking is built (some minimal images strip it)
)

#: Optional packages: missing → WARN, not ERROR. The system runs
#: without them but features will be missing or fallbacks will be
#: used.
OPTIONAL_PACKAGES: tuple[tuple[str, str], ...] = (
    # (import name, what it unlocks)
    ("pypdf", "PDF parsing in intake mode (fallback parser exists)"),
    ("docx", "DOCX parsing (python-docx)"),
)


# ── External tools (probed via PATH lookup) ───────────────────

#: External binaries used in build/dev workflows. Each entry is
#: ``(name, severity, what it's for)``. Missing → matching severity.
EXTERNAL_TOOLS: tuple[tuple[str, str, str], ...] = (
    ("node", "warn", "frontend build (only needed if you build the UI)"),
    ("npm",  "warn", "frontend dependency install"),
    ("git",  "info", "useful for development but not required at runtime"),
)


# ── Workspace layout ──────────────────────────────────────────

def workspace_root() -> Path:
    """Resolve the workspace root.

    Honors ``$CORTEX_WORKSPACE`` (used by ops to point at a
    persistent disk), otherwise defaults to ``./workspace`` relative
    to the current working directory. Checks call this lazily so
    tests can ``monkeypatch.setenv`` per-test."""
    override = os.environ.get("CORTEX_WORKSPACE")
    if override:
        return Path(override).resolve()
    return (Path.cwd() / "workspace").resolve()


#: Subdirectories the pipeline expects to exist under
#: ``workspace_root()``. Missing → ERROR, but the workspace check
#: ships a safe auto-fix that just creates them.
EXPECTED_WORKSPACE_DIRS: tuple[str, ...] = (
    "sources",   # raw uploaded PDFs/DOCX
    "parsed",    # parser output cache
    "bundles",   # built corpus bundles
    "artifacts", # batch results, exports
)


# ── Default ports ─────────────────────────────────────────────

#: Default backend port. Doctor checks if it's bindable; if it
#: isn't, that's a WARN (the server can start on a different port,
#: but the operator needs to know to set ``PORT=...``).
DEFAULT_WEB_PORT: int = 8000


# ── Repo-relative paths the runtime depends on ─────────────────

def repo_root() -> Path:
    """Best-effort guess at the repo root.

    Walks up from this file looking for a directory whose layout
    matches the cortex-presales repo: ``corpus/ontology/`` directory
    AND a top-level ``Makefile``. Both must be present; this avoids
    a false positive on the internal ``packages/corpus/`` package
    (which contains code, not the ontology data).
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (
            (parent / "corpus" / "ontology").is_dir()
            and (parent / "Makefile").is_file()
        ):
            return parent
    return Path.cwd()


#: Files the running web app expects to read at startup.
REQUIRED_REPO_FILES: tuple[str, ...] = (
    "corpus/ontology/cortex.yaml",
    "corpus/aliases.yaml",
)


__all__ = [
    "MIN_PYTHON",
    "REQUIRED_PACKAGES",
    "OPTIONAL_PACKAGES",
    "EXTERNAL_TOOLS",
    "EXPECTED_WORKSPACE_DIRS",
    "DEFAULT_WEB_PORT",
    "REQUIRED_REPO_FILES",
    "workspace_root",
    "repo_root",
]
