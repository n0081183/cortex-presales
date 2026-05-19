"""Tests for the read-only status API.

Uses FastAPI's TestClient (httpx under the hood) so no live server
needed. Also covers the CLI bind-host guard with main()."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from fastapi.testclient import TestClient

from cortex_sync.fetchers import MockFetcher
from cortex_sync.ir import SourceDefinition
from cortex_sync.ledger import SyncLedger
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.packager import write_active
from cortex_sync.status_api import build_app, main as api_main
from cortex_sync.workspace import Workspace


REPO = Path(__file__).resolve().parents[3]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"


# ─── Fixtures: build a workspace with one full pipeline run ───────


@pytest.fixture
def populated_workspace(tmp_path):
    """Workspace that has been through one full sync + an activated bundle."""
    workspace = Workspace.at(tmp_path / "ws")
    fix = tmp_path / "fix"
    fix.mkdir()
    (fix / "doc1.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam", "title": "XSIAM",
        "source_url": "https://x.example/d",
        "content": "Cortex XSIAM provides UEBA natively.",
    }), encoding="utf-8")

    with SyncLedger.open(workspace.ledger_path) as ledger:
        ledger.register_source(SourceDefinition(
            source_id="docs", label="Docs", base_url="https://x.example",
            fetcher_kind="mock", options={"fixture_root": str(fix)},
        ))
        engine = SyncEngine(
            workspace=workspace, ledger=ledger,
            manifest_schema_path=MANIFEST_SCHEMA,
        )
        out = engine.run_source("docs")
        # Activate the bundle.
        write_active(workspace.active_marker, out["bundle_id"])
        ledger.record_active_switch(out["bundle_id"], reason="install")
        # Force a failed run for /sync/runs?status=failed tests.
        with ledger._conn:  # noqa: SLF001
            ledger._conn.execute(
                "INSERT INTO sync_runs (run_id, action, status, "
                "started_at, error_msg) "
                "VALUES ('run_fa11ed00abcdef01', 'fetch', 'failed', "
                "'2026-05-17T00:00:00+00:00', 'simulated')",
            )
    return workspace, out


@pytest.fixture
def client(populated_workspace):
    workspace, _ = populated_workspace
    app = build_app(workspace)
    return TestClient(app)


# ─── /sync/status ─────────────────────────────────────────────────


def test_status_returns_active_bundle(client, populated_workspace):
    _, out = populated_workspace
    resp = client.get("/sync/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["active"]["bundle_id"] == out["bundle_id"]
    assert "disk_usage_bytes" in body
    assert body["disk_usage_bytes"]["total"] > 0
    assert len(body["recent_runs"]) > 0
    assert any(r["action"] == "fetch" for r in body["recent_runs"])


def test_status_returns_disk_breakdown(client):
    body = client.get("/sync/status").json()
    breakdown = body["disk_usage_bytes"]
    for key in ("sources", "parsed", "bundles", "artifacts", "total"):
        assert key in breakdown


# ─── /sync/runs ───────────────────────────────────────────────────


def test_runs_pagination(client):
    resp = client.get("/sync/runs?limit=2&offset=0")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) <= 2
    assert body["limit"] == 2
    assert body["offset"] == 0
    assert body["total"] >= 1


def test_runs_filter_by_status(client):
    resp = client.get("/sync/runs?status=failed")
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["run_id"] == "run_fa11ed00abcdef01"
    assert body["items"][0]["error_msg"] == "simulated"


def test_runs_limit_rejects_out_of_range(client):
    # 0 and >200 should fail validation
    assert client.get("/sync/runs?limit=0").status_code == 422
    assert client.get("/sync/runs?limit=999").status_code == 422


# ─── /sync/runs/{id} ──────────────────────────────────────────────


def test_run_detail_returns_payload(client, populated_workspace):
    workspace, out = populated_workspace
    # Find one real run id and verify it returns successfully.
    with SyncLedger.open(workspace.ledger_path) as ledger:
        recent = ledger.recent_runs(20)
    run = next((r for r in recent if r.action == "build"), recent[0])
    resp = client.get(f"/sync/runs/{run.run_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["run_id"] == run.run_id
    assert body["status"] in ("succeeded", "failed", "skipped", "started")
    # The build run was journalled with a payload dict; verify decode.
    if run.action == "build":
        assert body["payload"] is not None


def test_run_detail_404_on_missing(client):
    resp = client.get("/sync/runs/run_doesnotexist")
    assert resp.status_code == 404


# ─── /sync/bundles ────────────────────────────────────────────────


def test_bundles_list(client, populated_workspace):
    _, out = populated_workspace
    resp = client.get("/sync/bundles")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) >= 1
    bundle_ids = [b["bundle_id"] for b in body["items"]]
    assert out["bundle_id"] in bundle_ids


# ─── /sync/diffs/{id}/report ─────────────────────────────────────


def test_diff_report_returns_markdown(client, populated_workspace):
    _, out = populated_workspace
    resp = client.get(f"/sync/diffs/{out['diff_id']}/report")
    assert resp.status_code == 200
    assert "Change report" in resp.text
    # Plain text response.
    assert resp.headers["content-type"].startswith("text/plain")


def test_diff_report_404_on_missing(client):
    resp = client.get("/sync/diffs/diff_doesnotexist1234/report")
    assert resp.status_code == 404


# ─── Memory estimate on /sync/status (Wave L) ─────────────────────


def test_status_includes_file_size_memory_estimate(client):
    """No factory passed to build_app → fallback to file-size estimate.
    Must include manifest + lexical_cache sizes (if present) and
    a positive total."""
    body = client.get("/sync/status").json()
    mem = body.get("active_bundle_memory")
    assert mem is not None
    assert mem.get("source") == "file_size_estimate"
    assert mem["manifest_bytes"] > 0
    assert mem["total_bytes"] > 0


def test_status_uses_live_factory_memory_when_provided(
    populated_workspace, tmp_path,
):
    """When build_app is given a factory, /sync/status returns the
    live memory_estimate() shape (bundle_id, chunks_bytes, etc.)
    instead of the file_size_estimate."""
    from cortex_audit.writer import AuditWriter
    from cortex_corpus.aliases import load_aliases
    from cortex_corpus.ontology import load_ontology
    from cortex_sync.factory import VerifyEngineFactory

    workspace, _ = populated_workspace
    REPO = Path(__file__).resolve().parents[3]
    audit = AuditWriter.open(
        tmp_path / "audit_live.sqlite",
        REPO / "packages/audit/src/cortex_audit/schema/audit.sql",
    )
    factory = VerifyEngineFactory(
        workspace=workspace,
        ontology=load_ontology(REPO / "corpus/ontology/cortex.yaml"),
        aliases=load_aliases(REPO / "corpus/aliases.yaml"),
        audit=audit,
        manifest_schema_path=(
            REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
        ),
    )
    factory.get_engine()  # warm
    app = build_app(workspace, factory=factory)
    client = TestClient(app)
    body = client.get("/sync/status").json()
    mem = body["active_bundle_memory"]
    # Live shape: has bundle_id key and total_bytes from index estimate.
    assert mem["bundle_id"] is not None
    assert mem["total_bytes"] > 0
    assert "chunk_count" in mem
    # NOT the file-size shape.
    assert mem.get("source") != "file_size_estimate"


# ─── CLI bind-host guard ──────────────────────────────────────────


def test_main_refuses_public_bind_without_flag(tmp_path, capsys):
    code = api_main([
        "--workspace", str(tmp_path / "ws"),
        "--host", "0.0.0.0",
        "--port", "9999",
    ])
    assert code == 2
    err = capsys.readouterr().err
    assert "refusing to bind" in err
    assert "--bind-public" in err


def test_main_accepts_localhost_without_flag(tmp_path, capsys, monkeypatch):
    """127.0.0.1 must NOT require --bind-public. We mock uvicorn.run
    so the test doesn't actually start a server."""
    called = {}

    def fake_run(app, host, port, log_level):
        called["host"] = host
        called["port"] = port

    monkeypatch.setattr("uvicorn.run", fake_run)
    code = api_main([
        "--workspace", str(tmp_path / "ws"),
        "--host", "127.0.0.1", "--port", "9999",
    ])
    assert code == 0
    assert called["host"] == "127.0.0.1"


def test_main_warns_on_zero_bind_with_flag(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("uvicorn.run", lambda **kw: None)
    monkeypatch.setattr("uvicorn.run",
                        lambda app, host, port, log_level: None)
    code = api_main([
        "--workspace", str(tmp_path / "ws"),
        "--host", "0.0.0.0", "--port", "9999",
        "--bind-public",
    ])
    assert code == 0
    err = capsys.readouterr().err
    assert "binding 0.0.0.0" in err
    assert "reverse proxy" in err
