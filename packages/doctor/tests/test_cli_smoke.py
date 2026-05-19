"""CLI-level smoke tests.

Asserts the ``cortex-doctor`` command works end-to-end as a
subprocess, returns the right exit codes, and emits parseable JSON
in --json mode. Subprocess-level so we exercise argparse + main()
together, not just the runner.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


PKG_SRC = Path(__file__).resolve().parents[1] / "src"


def _run_cli(*args, env_extra=None, cwd=None) -> subprocess.CompletedProcess:
    """Invoke ``python -m cortex_doctor`` with the doctor src on
    PYTHONPATH so the test doesn't depend on a pip install."""
    env = os.environ.copy()
    env["PYTHONPATH"] = (
        str(PKG_SRC) + os.pathsep + env.get("PYTHONPATH", "")
    )
    env["NO_COLOR"] = "1"  # deterministic output
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "cortex_doctor", *args],
        capture_output=True, text=True, env=env, cwd=cwd,
        timeout=30,
    )


def test_cli_help_shows_examples():
    """--help should describe the flags and include the examples block
    from the docstring."""
    res = _run_cli("--help")
    assert res.returncode == 0
    assert "Examples:" in res.stdout
    assert "--fix" in res.stdout
    assert "--diagnose" in res.stdout


def test_cli_default_run_returns_blocked_on_empty_workspace(tmp_path):
    """No workspace + no flags → BLOCKED status, exit code 1.
    Sanity-check the exit code wiring."""
    res = _run_cli(
        env_extra={"CORTEX_WORKSPACE": str(tmp_path / "ws")},
    )
    # 1 = blocked, 0 = ready/degraded, 2 = internal error.
    assert res.returncode == 1
    assert "BLOCKED" in res.stdout


def test_cli_fix_creates_workspace_and_a_followup_run_is_green(
    tmp_path,
):
    """``--fix`` applies safe auto-fixes after the checks complete;
    the report status still reflects the pre-fix state because we
    don't re-run checks in the same invocation. The contract is:
    after --fix, the FS is healed; a *follow-up* run with no flags
    should be ready/degraded (exit 0)."""
    ws = tmp_path / "ws"
    res = _run_cli(
        "--fix",
        env_extra={"CORTEX_WORKSPACE": str(ws)},
    )
    assert ws.exists(), res.stderr
    assert "auto-fixes applied" in res.stdout
    # Confirm the auto-fix actually wrote to the FS.
    assert (ws / "sources").is_dir()
    assert (ws / "audit.sqlite").exists()
    # Follow-up run with no flags: workspace is now healthy → exit 0.
    res2 = _run_cli(env_extra={"CORTEX_WORKSPACE": str(ws)})
    assert res2.returncode == 0, res2.stdout


def test_cli_json_output_is_valid_and_has_expected_shape(tmp_path):
    """--json should produce parseable JSON with the documented
    top-level keys."""
    res = _run_cli(
        "--json",
        env_extra={"CORTEX_WORKSPACE": str(tmp_path / "ws")},
    )
    payload = json.loads(res.stdout)
    assert "status" in payload
    assert "results" in payload
    assert "counts" in payload
    assert isinstance(payload["results"], list)
    assert payload["counts"]["error"] >= 1  # workspace missing


def test_cli_strict_promotes_warn_to_failure(tmp_path):
    """--strict: degraded (any WARN) → exit 1.

    Fix the workspace first so the run would normally be DEGRADED,
    not BLOCKED."""
    ws = tmp_path / "ws"
    # First, fix everything.
    _run_cli("--fix", env_extra={"CORTEX_WORKSPACE": str(ws)})
    # Now re-run with --strict — should still WARN about no bundles.
    res = _run_cli(
        "--strict",
        env_extra={"CORTEX_WORKSPACE": str(ws)},
    )
    # Strict mode promotes degraded → exit 1.
    assert res.returncode == 1
    assert "DEGRADED" in res.stdout


def test_cli_log_file_creates_jsonl_with_run_start_and_complete(
    tmp_path,
):
    """--log-file should produce a JSONL with at minimum run_start
    and run_complete events."""
    log = tmp_path / "events.jsonl"
    _run_cli(
        "--log-file", str(log),
        env_extra={"CORTEX_WORKSPACE": str(tmp_path / "ws")},
    )
    assert log.exists()
    events = [
        json.loads(line)
        for line in log.read_text().strip().split("\n")
    ]
    event_names = [e["event"] for e in events]
    assert "run_start" in event_names
    assert "run_complete" in event_names
    # Every check_complete event has the keys the consumer needs.
    for e in events:
        if e["event"] == "check_complete":
            assert "name" in e
            assert "severity" in e
            assert "elapsed_ms" in e


def test_cli_verbose_includes_ok_rows(tmp_path):
    """Without -v, OK rows are hidden. With -v they appear."""
    ws = tmp_path / "ws"
    _run_cli("--fix", env_extra={"CORTEX_WORKSPACE": str(ws)})
    default = _run_cli(
        env_extra={"CORTEX_WORKSPACE": str(ws)},
    )
    verbose = _run_cli(
        "-v",
        env_extra={"CORTEX_WORKSPACE": str(ws)},
    )
    # Verbose includes 'python-version' (an OK in default mode);
    # default mode hides it.
    assert "python-version" not in default.stdout
    assert "python-version" in verbose.stdout
