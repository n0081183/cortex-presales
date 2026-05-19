"""Test fixtures for the cortex-doctor package."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest


# Make ``src/`` importable without an install.
_PKG_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_PKG_SRC) not in sys.path:
    sys.path.insert(0, str(_PKG_SRC))


@pytest.fixture
def fresh_workspace(tmp_path, monkeypatch) -> Path:
    """Point CORTEX_WORKSPACE at a tmp dir and yield the path.

    The dir does not exist on entry — that's the point. Most tests
    want to assert "doctor sees missing workspace" or "auto-fix
    creates it"; pre-existing tmp_path subdirs would defeat both.
    """
    target = tmp_path / "ws"
    monkeypatch.setenv("CORTEX_WORKSPACE", str(target))
    return target


@pytest.fixture
def populated_workspace(fresh_workspace) -> Path:
    """A workspace that already has the expected subdirs + empty
    audit DB. Used to test the "everything healthy" path."""
    fresh_workspace.mkdir(parents=True)
    for d in ("sources", "parsed", "bundles", "artifacts"):
        (fresh_workspace / d).mkdir()
    # Empty file is enough for the present-check; the integrity
    # check opens it and runs PRAGMA integrity_check.
    import sqlite3
    with sqlite3.connect(fresh_workspace / "audit.sqlite") as conn:
        conn.execute("CREATE TABLE schema_meta (id INTEGER)")
    return fresh_workspace
