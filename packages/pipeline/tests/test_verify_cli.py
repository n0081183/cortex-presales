"""Tests for the `cortex verify` CLI.

Exercises:
  - Exit code 2 when workspace has no active bundle
  - Exit code 2 when active.txt points at missing bundle
  - JSONL output shape across multiple --input args
  - Factory stays alive across inputs (only one bundle-load)
  - --input-file path with comments + blank lines
  - --pretty pretty-prints
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
import yaml

from cortex_pipeline.cli import main
from cortex_sync.fetchers import MockFetcher
from cortex_sync.ir import SourceDefinition
from cortex_sync.ledger import SyncLedger
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.packager import write_active
from cortex_sync.workspace import Workspace


REPO = Path(__file__).resolve().parents[3]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"


# ─── Fixtures ─────────────────────────────────────────────────────


@pytest.fixture
def workspace_with_bundle(tmp_path):
    """Build a real bundle and activate it. Returns (workspace, bundle_id)."""
    workspace = Workspace.at(tmp_path / "ws")
    with SyncLedger.open(workspace.ledger_path) as ledger:
        fix = workspace.root / "fix"
        fix.mkdir()
        (fix / "xsiam.yaml").write_text(yaml.safe_dump({
            "product_id": "xsiam",
            "title": "Cortex XSIAM",
            "source_url": "https://docs-cortex.paloaltonetworks.com/r/xsiam",
            "content": (
                "Cortex XSIAM natively provides UEBA out of the box.\n\n"
                "The platform supports user behavior analytics natively."
            ),
        }), encoding="utf-8")
        ledger.register_source(SourceDefinition(
            source_id="src_a", label="src", base_url="https://x.example",
            fetcher_kind="mock", options={"fixture_root": str(fix)},
        ))
        engine = SyncEngine(
            workspace=workspace, ledger=ledger,
            manifest_schema_path=MANIFEST_SCHEMA,
        )
        out = engine.run_source("src_a")
        bundle_id = out["bundle_id"]
        # Manually activate (run_source does not auto-switch).
        write_active(workspace.active_marker, bundle_id)
        ledger.record_active_switch(bundle_id, reason="install")
    return workspace, bundle_id


# ─── Tests ────────────────────────────────────────────────────────


def test_verify_cli_exit_2_when_no_active(tmp_path, capsys):
    """No active.txt → exit code 2 + hint on stderr."""
    workspace = Workspace.at(tmp_path / "ws")
    rc = main([
        "--workspace", str(workspace.root),
        "--input", "Does Cortex XSIAM provide UEBA natively?",
    ])
    assert rc == 2
    err = capsys.readouterr().err
    assert "no active bundle" in err
    assert "cortex sync run" in err


def test_verify_cli_exit_2_when_bundle_missing(tmp_path, capsys):
    """active.txt points at a bundle that doesn't exist → exit 2 +
    different hint."""
    workspace = Workspace.at(tmp_path / "ws")
    write_active(workspace.active_marker, "bundle_doesnotexist1234")
    rc = main([
        "--workspace", str(workspace.root),
        "--input", "x",
    ])
    assert rc == 2
    err = capsys.readouterr().err
    assert "bundle_doesnotexist1234" in err
    assert "rollback" in err or "Re-import" in err


def test_verify_cli_single_input_jsonl(workspace_with_bundle, capsys):
    """One --input → exactly one JSON line on stdout with the
    expected fields."""
    workspace, bundle_id = workspace_with_bundle
    rc = main([
        "--workspace", str(workspace.root),
        "--input", "Does Cortex XSIAM provide UEBA natively?",
        "--product", "xsiam",
    ])
    assert rc == 0
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if ln]
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["bundle_id"] == bundle_id
    assert rec["input_text"] == "Does Cortex XSIAM provide UEBA natively?"
    assert rec["product_scope"] == ["xsiam"]
    assert rec["overall_support_kind"] in (
        "native", "module", "third_party", "missing",
        "inconclusive", "contradiction",
    )
    assert 0.0 <= rec["overall_confidence"] <= 1.0
    assert "per_product" in rec and isinstance(rec["per_product"], list)
    assert rec["per_product"][0]["product_id"] == "xsiam"


def test_verify_cli_batch_reuses_factory(
    workspace_with_bundle, capsys, monkeypatch,
):
    """Multiple --input args → N JSON lines, with the factory paying
    exactly one bundle-load. We assert one-load by hooking the
    factory's _build_engine and counting calls.

    Wave L renamed `_load_bundle` to `_build_engine` because the
    method now returns the constructed engine (for copy-on-write
    swap) instead of mutating self._engine in place.
    """
    workspace, bundle_id = workspace_with_bundle
    from cortex_sync.factory import VerifyEngineFactory

    load_count = {"n": 0}
    orig = VerifyEngineFactory._build_engine

    def spy(self, *a, **kw):
        load_count["n"] += 1
        return orig(self, *a, **kw)

    monkeypatch.setattr(VerifyEngineFactory, "_build_engine", spy)

    rc = main([
        "--workspace", str(workspace.root),
        "--input", "Does Cortex XSIAM support UEBA natively?",
        "--input", "Does Cortex XSIAM include SOAR playbooks?",
        "--input", "Is Cortex XSIAM a SIEM replacement?",
        "--product", "xsiam",
    ])
    assert rc == 0
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if ln]
    assert len(lines) == 3
    # One load total for the whole batch — the eager probe in _build_factory.
    assert load_count["n"] == 1, (
        f"factory loaded the bundle {load_count['n']} times; "
        f"expected exactly 1"
    )


def test_verify_cli_input_file(workspace_with_bundle, capsys, tmp_path):
    """--input-file reads one input per line, skipping blanks + comments."""
    workspace, _ = workspace_with_bundle
    inp = tmp_path / "questions.txt"
    inp.write_text(
        "# this is a comment, ignored\n"
        "Does Cortex XSIAM support UEBA?\n"
        "\n"
        "Does Cortex XSIAM include SOAR?\n",
        encoding="utf-8",
    )
    rc = main([
        "--workspace", str(workspace.root),
        "--input-file", str(inp),
        "--product", "xsiam",
    ])
    assert rc == 0
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if ln]
    assert len(lines) == 2


def test_verify_cli_pretty(workspace_with_bundle, capsys):
    workspace, _ = workspace_with_bundle
    rc = main([
        "--workspace", str(workspace.root),
        "--input", "Does Cortex XSIAM support UEBA?",
        "--pretty",
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "{\n  " in out
    obj = json.loads(out.strip())
    assert "bundle_id" in obj


def test_verify_cli_requires_at_least_one_input(tmp_path, capsys):
    workspace = Workspace.at(tmp_path / "ws")
    rc = main([
        "--workspace", str(workspace.root),
    ])
    assert rc == 2
    err = capsys.readouterr().err
    assert "--input" in err
