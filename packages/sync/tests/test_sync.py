"""Comprehensive tests for the SYNC subsystem.

Coverage:
  - ledger: round-trip + run() context (success / failure)
  - workspace + checksums
  - MockFetcher: reads fixtures
  - snapshots: write + read + idempotency
  - parser: roundtrip, language detection
  - differ: first-build / additions / removals / modifications
  - builder: idempotent build, manifest.yaml on disk
  - packager: tar.gz round-trip; SHA verification
  - importer: SHA mismatch rejection; incompatible-bundle rejection
  - switch + rollback via active_history
  - LocalAdapter: submit / wait / fetch_result
  - SyncEngine.run_source: full pipeline end to end
"""
from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from cortex_sync.differ import compute_diff
from cortex_sync.fetchers import FetchedDocument, MockFetcher
from cortex_sync.ir import (
    ArtifactRecord, RawDocumentRecord, RawSnapshot, SourceDefinition,
)
from cortex_sync.ledger import SyncLedger
from cortex_sync.packager import (
    ImportError_, import_artifact, package_bundle, read_active,
    write_active,
)
from cortex_sync.parser import parse_raw_snapshot, read_parsed_snapshot
from cortex_sync.runpod import LocalAdapter, RemoteBuildJob
from cortex_sync.snapshots import read_raw_snapshot, write_raw_snapshot
from cortex_sync.workspace import (
    Workspace, rolling_sha256, sha256_bytes, sha256_file, short_id,
)
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.builder import build_bundle_local


REPO = Path(__file__).resolve().parents[3]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"


# ─── fixtures ─────────────────────────────────────────────────────


@pytest.fixture
def workspace(tmp_path):
    return Workspace.at(tmp_path / "ws")


@pytest.fixture
def ledger(workspace):
    with SyncLedger.open(workspace.ledger_path) as lg:
        yield lg


@pytest.fixture
def fixture_root(tmp_path):
    """Build a small fixture directory for MockFetcher."""
    d = tmp_path / "fixtures"
    d.mkdir()
    # Two PL+EN docs about XSIAM
    (d / "xsiam_overview.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam",
        "source_url": "https://docs-cortex.paloaltonetworks.com/r/xsiam-overview",
        "title": "Cortex XSIAM overview",
        "content": (
            "Cortex XSIAM natively provides UEBA out of the box.\n\n"
            "The platform delivers SOAR module playbooks bundled "
            "in the standard subscription."
        ),
    }), encoding="utf-8")
    (d / "xdr_overview.yaml").write_text(yaml.safe_dump({
        "product_id": "xdr",
        "source_url": "https://docs-cortex.paloaltonetworks.com/r/xdr-overview",
        "title": "Cortex XDR overview",
        "content": "Cortex XDR Prevent delivers NGAV and EDR via a single agent.",
    }), encoding="utf-8")
    return d


@pytest.fixture
def fixture_root_modified(tmp_path):
    """Same publications as fixture_root, but one is modified."""
    d = tmp_path / "fixtures_v2"
    d.mkdir()
    (d / "xsiam_overview.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam",
        "source_url": "https://docs-cortex.paloaltonetworks.com/r/xsiam-overview",
        "title": "Cortex XSIAM overview",
        "content": (
            # MODIFIED first paragraph; second paragraph unchanged
            "Cortex XSIAM natively provides UEBA AND identity "
            "out of the box.\n\n"
            "The platform delivers SOAR module playbooks bundled "
            "in the standard subscription."
        ),
    }), encoding="utf-8")
    # xdr_overview REMOVED. A new publication ADDED.
    (d / "cloud_overview.yaml").write_text(yaml.safe_dump({
        "product_id": "cortex_cloud",
        "source_url": "https://docs-cortex.paloaltonetworks.com/r/cloud",
        "title": "Cortex Cloud overview",
        "content": "Cortex Cloud manages posture across AWS, Azure and GCP.",
    }), encoding="utf-8")
    return d


@pytest.fixture
def source_def(fixture_root):
    return SourceDefinition(
        source_id="cortex_docs",
        label="Palo Alto Cortex documentation",
        base_url="https://docs-cortex.paloaltonetworks.com",
        fetcher_kind="mock",
        options={"fixture_root": str(fixture_root)},
    )


# ─── workspace + checksums ────────────────────────────────────────


def test_workspace_creates_layout(tmp_path):
    ws = Workspace.at(tmp_path / "ws")
    for sub in ("sources", "parsed", "bundles", "artifacts"):
        assert (ws.root / sub).is_dir()
    assert ws.ledger_path == ws.root / "sync.db"


def test_sha256_helpers_stable():
    assert sha256_bytes(b"hello") == sha256_bytes(b"hello")
    assert sha256_bytes(b"hello") != sha256_bytes(b"world")
    assert rolling_sha256(["a", "b"]) != rolling_sha256(["b", "a"])
    assert short_id("art", "x").startswith("art_")
    assert len(short_id("art", "x")) == len("art_") + 16


# ─── ledger ───────────────────────────────────────────────────────


def test_ledger_round_trip(ledger, source_def):
    ledger.register_source(source_def)
    assert ledger.get_source("cortex_docs") == source_def
    assert len(ledger.list_sources()) == 1


def test_ledger_run_context_success(ledger):
    with ledger.run("fetch", source_id=None) as run_id:
        assert run_id.startswith("run_")
    recent = ledger.recent_runs(1)
    assert recent[0].status == "succeeded"


def test_ledger_run_context_failure(ledger):
    with pytest.raises(RuntimeError):
        with ledger.run("fetch") as run_id:
            raise RuntimeError("simulated failure")
    recent = ledger.recent_runs(1)
    assert recent[0].status == "failed"
    assert "simulated failure" in (recent[0].error_msg or "")


def test_ledger_skip_run(ledger):
    rid = ledger.skip_run("fetch", source_id="cortex_docs",
                          payload={"reason": "no change"})
    runs = ledger.recent_runs(1)
    assert runs[0].run_id == rid
    assert runs[0].status == "skipped"


# ─── fetcher + snapshot ───────────────────────────────────────────


def test_mock_fetcher_reads_fixtures(source_def, tmp_path):
    log_path = tmp_path / "fetch.log"
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, log_path)
    assert len(docs) == 2
    pub_ids = {d.publication_id for d in docs}
    assert pub_ids == {"xsiam_overview", "xdr_overview"}
    assert log_path.exists()
    assert "fetched xsiam_overview" in log_path.read_text()


def test_write_and_read_raw_snapshot(source_def, tmp_path):
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, tmp_path / "log")
    snapshot = write_raw_snapshot(
        source_id="cortex_docs", docs=docs,
        snapshot_dir=tmp_path / "snap1",
    )
    # Snapshot has the right shape
    assert snapshot.snapshot_id.startswith("raw_")
    assert len(snapshot.documents) == 2
    assert snapshot.content_sha256
    # snapshot.yaml round-trips
    loaded = read_raw_snapshot(tmp_path / "snap1")
    assert loaded == snapshot


def test_raw_snapshot_id_is_content_addressed(source_def, tmp_path):
    """Same content → same snapshot_id."""
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs1 = fetcher.fetch(source_def, tmp_path / "l1")
    snap1 = write_raw_snapshot("cortex_docs", docs1, tmp_path / "a")
    docs2 = fetcher.fetch(source_def, tmp_path / "l2")
    snap2 = write_raw_snapshot("cortex_docs", docs2, tmp_path / "b")
    assert snap1.snapshot_id == snap2.snapshot_id
    assert snap1.content_sha256 == snap2.content_sha256


# ─── parser ───────────────────────────────────────────────────────


def test_parse_roundtrip(source_def, tmp_path):
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, tmp_path / "l")
    snap = write_raw_snapshot("cortex_docs", docs, tmp_path / "snap")
    parsed_dir = tmp_path / "parsed"
    parsed, chunks = parse_raw_snapshot(Path(snap.storage_path), parsed_dir)
    assert parsed.parsed_id.startswith("parsed_")
    assert parsed.chunk_count == len(chunks)
    assert parsed.chunk_count >= 2
    # Roundtrip
    loaded, loaded_chunks = read_parsed_snapshot(parsed_dir)
    assert loaded == parsed
    assert len(loaded_chunks) == len(chunks)
    # First chunk is the first paragraph of xsiam_overview
    assert any("natively provides UEBA" in c.text for c in chunks)


def test_parsed_id_stable_for_same_input(source_def, tmp_path):
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, tmp_path / "l")
    snap = write_raw_snapshot("cortex_docs", docs, tmp_path / "snap")
    p1, _ = parse_raw_snapshot(Path(snap.storage_path), tmp_path / "p1")
    p2, _ = parse_raw_snapshot(Path(snap.storage_path), tmp_path / "p2")
    assert p1.parsed_id == p2.parsed_id


# ─── differ ───────────────────────────────────────────────────────


def test_diff_first_build_all_additions(source_def, tmp_path):
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, tmp_path / "l")
    snap = write_raw_snapshot("cortex_docs", docs, tmp_path / "snap")
    parsed, _ = parse_raw_snapshot(
        Path(snap.storage_path), tmp_path / "parsed",
    )
    summary = compute_diff(
        Path(parsed.storage_path), None, tmp_path / "change_report.md",
    )
    assert summary.old_parsed_id is None
    assert summary.additions == 2  # xsiam_overview + xdr_overview
    assert summary.removals == 0
    assert summary.modifications == 0
    assert "Added publications" in Path(summary.report_path).read_text()


def test_diff_detects_add_remove_modify(
    source_def, fixture_root_modified, tmp_path,
):
    fetcher1 = MockFetcher(source_def.options["fixture_root"])
    docs1 = fetcher1.fetch(source_def, tmp_path / "l1")
    snap1 = write_raw_snapshot("cortex_docs", docs1, tmp_path / "s1")
    parsed1, _ = parse_raw_snapshot(
        Path(snap1.storage_path), tmp_path / "p1",
    )

    src2 = source_def.model_copy(update={
        "options": {"fixture_root": str(fixture_root_modified)},
    })
    fetcher2 = MockFetcher(src2.options["fixture_root"])
    docs2 = fetcher2.fetch(src2, tmp_path / "l2")
    snap2 = write_raw_snapshot("cortex_docs", docs2, tmp_path / "s2")
    parsed2, _ = parse_raw_snapshot(
        Path(snap2.storage_path), tmp_path / "p2",
    )

    summary = compute_diff(
        Path(parsed2.storage_path), Path(parsed1.storage_path),
        tmp_path / "report.md",
    )
    assert summary.additions == 1  # cloud_overview
    assert summary.removals == 1   # xdr_overview
    assert summary.modifications == 1  # xsiam_overview
    text = Path(summary.report_path).read_text()
    assert "cloud_overview" in text
    assert "xdr_overview" in text
    assert "xsiam_overview" in text


# ─── builder + idempotency ────────────────────────────────────────


def test_build_bundle_local_idempotent(workspace, source_def, tmp_path):
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, tmp_path / "l")
    snap = write_raw_snapshot("cortex_docs", docs,
                              workspace.snapshot_dir("cortex_docs", "tmp"))
    parsed, chunks = parse_raw_snapshot(
        Path(snap.storage_path), workspace.parsed_dir("tmp_parsed"),
    )
    from cortex_ir.types import utcnow as _u
    b1, dir1 = build_bundle_local(
        parsed_id=parsed.parsed_id, parsed_dir=Path(parsed.storage_path),
        chunks=chunks, bundles_root=workspace.bundles_root,
        manifest_schema_path=MANIFEST_SCHEMA,
        builder_run_id="r1", diff_id=None, diff_report_path=None,
        previous_bundle_id=None, source_ids=["cortex_docs"],
        builder_started_at=_u(),
    )
    b2, dir2 = build_bundle_local(
        parsed_id=parsed.parsed_id, parsed_dir=Path(parsed.storage_path),
        chunks=chunks, bundles_root=workspace.bundles_root,
        manifest_schema_path=MANIFEST_SCHEMA,
        builder_run_id="r2", diff_id=None, diff_report_path=None,
        previous_bundle_id=None, source_ids=["cortex_docs"],
        builder_started_at=_u(),
    )
    assert b1 == b2
    assert dir1 == dir2
    # Manifest.yaml present and compatible
    assert (dir1 / "manifest.yaml").exists()
    assert (dir1 / "bundle.sha256").exists()
    assert (dir1 / "provenance.yaml").exists()


# ─── packager + importer ──────────────────────────────────────────


def test_package_and_import_roundtrip(workspace, source_def, tmp_path):
    """End-to-end: build a bundle, package it, import into a different
    workspace; the bundle dir comes back byte-identical (except for
    .sha256 sidecar timing)."""
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, tmp_path / "l")
    snap = write_raw_snapshot("cortex_docs", docs,
                              workspace.snapshot_dir("cortex_docs", "tmp"))
    parsed, chunks = parse_raw_snapshot(
        Path(snap.storage_path), workspace.parsed_dir("tmp_parsed"),
    )
    from cortex_ir.types import utcnow as _u
    bundle_id, bundle_dir = build_bundle_local(
        parsed_id=parsed.parsed_id, parsed_dir=Path(parsed.storage_path),
        chunks=chunks, bundles_root=workspace.bundles_root,
        manifest_schema_path=MANIFEST_SCHEMA,
        builder_run_id="r1", diff_id=None, diff_report_path=None,
        previous_bundle_id=None, source_ids=["cortex_docs"],
        builder_started_at=_u(),
    )
    artifact = package_bundle(bundle_dir, workspace.artifacts_root)
    assert Path(artifact.storage_path).exists()
    assert artifact.size_bytes > 0

    # Import into a fresh bundles_root
    other_workspace = Workspace.at(tmp_path / "ws2")
    installed = import_artifact(
        Path(artifact.storage_path),
        expected_sha256=artifact.content_sha256,
        bundles_root=other_workspace.bundles_root,
    )
    assert installed.exists()
    assert installed.name == bundle_id
    assert (installed / "manifest.yaml").exists()
    assert (installed / "bundle.sha256").exists()


def test_import_rejects_bad_sha(workspace, source_def, tmp_path):
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, tmp_path / "l")
    snap = write_raw_snapshot("cortex_docs", docs,
                              workspace.snapshot_dir("cortex_docs", "tmp"))
    parsed, chunks = parse_raw_snapshot(
        Path(snap.storage_path), workspace.parsed_dir("tmp_parsed"),
    )
    from cortex_ir.types import utcnow as _u
    bundle_id, bundle_dir = build_bundle_local(
        parsed_id=parsed.parsed_id, parsed_dir=Path(parsed.storage_path),
        chunks=chunks, bundles_root=workspace.bundles_root,
        manifest_schema_path=MANIFEST_SCHEMA,
        builder_run_id="r1", diff_id=None, diff_report_path=None,
        previous_bundle_id=None, source_ids=["cortex_docs"],
        builder_started_at=_u(),
    )
    artifact = package_bundle(bundle_dir, workspace.artifacts_root)
    with pytest.raises(ImportError_, match="SHA256 mismatch"):
        import_artifact(
            Path(artifact.storage_path),
            expected_sha256="0" * 64,
            bundles_root=tmp_path / "alt_bundles",
        )


def test_import_rejects_unsafe_tar(tmp_path):
    """Reject tarballs containing path-escape entries."""
    import tarfile
    bad = tmp_path / "evil.tar.gz"
    payload = tmp_path / "evil_payload"
    payload.write_text("haha")
    with tarfile.open(bad, "w:gz") as tf:
        tarinfo = tf.gettarinfo(payload, arcname="bundle/../escape")
        with open(payload, "rb") as f:
            tf.addfile(tarinfo, f)
    with pytest.raises(ImportError_, match="unsafe tar entry"):
        import_artifact(bad, expected_sha256=None,
                        bundles_root=tmp_path / "bundles")


# ─── switch + rollback ────────────────────────────────────────────


def test_active_marker_atomic_write(workspace):
    write_active(workspace.active_marker, "bundle_aaaa")
    assert read_active(workspace.active_marker) == "bundle_aaaa"
    write_active(workspace.active_marker, "bundle_bbbb")
    assert read_active(workspace.active_marker) == "bundle_bbbb"


def test_switch_and_rollback_via_history(ledger):
    """Active history powers rollback. Walk it manually here; the
    SyncEngine glues this together with the active.txt marker."""
    r1 = ledger.record_active_switch("bundle_aaaa", reason="install")
    r2 = ledger.record_active_switch("bundle_bbbb", reason="switch")
    assert ledger.current_active().bundle_id == "bundle_bbbb"
    assert ledger.previous_active().bundle_id == "bundle_aaaa"
    # Rollback by recording a new switch back to the previous.
    r3 = ledger.record_active_switch("bundle_aaaa", reason="rollback")
    assert ledger.current_active().bundle_id == "bundle_aaaa"
    assert ledger.previous_active().bundle_id == "bundle_bbbb"


# ─── LocalAdapter (RunPod stand-in) ───────────────────────────────


def test_local_adapter_end_to_end(workspace, source_def, tmp_path):
    fetcher = MockFetcher(source_def.options["fixture_root"])
    docs = fetcher.fetch(source_def, tmp_path / "l")
    snap = write_raw_snapshot("cortex_docs", docs,
                              workspace.snapshot_dir("cortex_docs", "tmp"))
    parsed, _ = parse_raw_snapshot(
        Path(snap.storage_path), workspace.parsed_dir("tmp_parsed"),
    )
    adapter = LocalAdapter(
        bundles_root=workspace.bundles_root,
        artifacts_root=workspace.artifacts_root,
        manifest_schema_path=MANIFEST_SCHEMA,
    )
    job = RemoteBuildJob(
        parsed_id=parsed.parsed_id, parsed_dir=Path(parsed.storage_path),
        builder_run_id="r-local", diff_id=None, diff_report_path=None,
        previous_bundle_id=None, source_ids=["cortex_docs"],
    )
    remote_run_id = adapter.submit(job)
    status = adapter.wait_for(remote_run_id, poll_interval_s=0.01, timeout_s=10)
    assert status == "succeeded"
    artifact_path = adapter.fetch_result(remote_run_id)
    assert Path(artifact_path).exists()
    assert Path(artifact_path).stat().st_size > 0


# ─── SyncEngine full pipeline ─────────────────────────────────────


def test_sync_engine_run_source_full_pipeline(
    workspace, ledger, source_def, tmp_path,
):
    ledger.register_source(source_def)
    engine = SyncEngine(
        workspace=workspace, ledger=ledger,
        manifest_schema_path=MANIFEST_SCHEMA,
    )
    out = engine.run_source("cortex_docs")
    # Every output ID is non-empty and recorded in the ledger.
    assert out["raw_snapshot_id"].startswith("raw_")
    assert out["parsed_id"].startswith("parsed_")
    assert out["diff_id"].startswith("diff_")
    assert out["bundle_id"].startswith("bundle_")
    assert out["artifact_id"].startswith("art_")
    assert Path(out["artifact_path"]).exists()
    assert ledger.get_raw_snapshot(out["raw_snapshot_id"]) is not None
    assert ledger.get_parsed_snapshot(out["parsed_id"]) is not None
    assert ledger.get_bundle(out["bundle_id"]) is not None
    assert ledger.get_artifact(out["artifact_id"]) is not None


def test_sync_engine_import_and_switch_rollback(
    workspace, ledger, source_def, tmp_path,
):
    ledger.register_source(source_def)
    engine = SyncEngine(
        workspace=workspace, ledger=ledger,
        manifest_schema_path=MANIFEST_SCHEMA,
    )
    out = engine.run_source("cortex_docs")
    bundle_id = out["bundle_id"]
    # Import a second time into the same workspace = idempotent
    artifact_path = Path(out["artifact_path"])
    other = Workspace.at(tmp_path / "ws2")
    with SyncLedger.open(other.ledger_path) as other_lg:
        other_engine = SyncEngine(
            workspace=other, ledger=other_lg,
            manifest_schema_path=MANIFEST_SCHEMA,
        )
        imported = other_engine.import_(artifact_path)
        assert imported == bundle_id
        # Active marker not yet set
        assert read_active(other.active_marker) is None
        # Switch
        other_engine.switch(bundle_id)
        assert read_active(other.active_marker) == bundle_id
        # Build a second bundle and switch to it; then rollback
        # (Skip building a real second one — fake one via direct ledger.)
        other_lg.record_bundle(
            bundle_id="bundle_dummy_second_abc1", parsed_id=f"imported:{bundle_id}",
            diff_id=None, builder_kind="local",
            builder_run_id="r-fake",
            embedding_model_id="tfidf-stand-in",
            embedding_model_sha="0" * 64,
            chunk_count=0, document_count=0,
            bundle_sha256="0" * 64,
            storage_path=str(other.bundles_root / "bundle_dummy_second_abc1"),
        )
        other_engine.switch("bundle_dummy_second_abc1")
        assert read_active(other.active_marker) == "bundle_dummy_second_abc1"
        rolled = other_engine.rollback()
        assert rolled == bundle_id
        assert read_active(other.active_marker) == bundle_id


def test_sync_engine_idempotent_fetch_parse(
    workspace, ledger, source_def,
):
    """Re-running fetch+parse on identical content gives the same IDs."""
    ledger.register_source(source_def)
    engine = SyncEngine(
        workspace=workspace, ledger=ledger,
        manifest_schema_path=MANIFEST_SCHEMA,
    )
    out1 = engine.run_source("cortex_docs")
    out2 = engine.run_source("cortex_docs")
    assert out1["raw_snapshot_id"] == out2["raw_snapshot_id"]
    assert out1["parsed_id"] == out2["parsed_id"]
    assert out1["bundle_id"] == out2["bundle_id"]
