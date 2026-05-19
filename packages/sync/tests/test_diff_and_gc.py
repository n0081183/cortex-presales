"""Tests for Item 4 (semantic diff) and Item 5 (GC)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from cortex_sync.differ import compute_diff, _normalize, _semantic_sha
from cortex_sync.fetchers import MockFetcher
from cortex_sync.gc import apply_gc, plan_gc
from cortex_sync.ir import SourceDefinition
from cortex_sync.ledger import SyncLedger
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.parser import parse_raw_snapshot
from cortex_sync.snapshots import write_raw_snapshot
from cortex_sync.workspace import Workspace


REPO = Path(__file__).resolve().parents[3]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"


# ─── Semantic diff ────────────────────────────────────────────────


def test_normalize_collapses_whitespace_and_strips_tags():
    assert _normalize("hello   world") == "hello world"
    assert _normalize("<p>hello</p> <b>world</b>") == "hello world"
    assert _normalize("\n\nA\tB\nC\n") == "a b c"


def test_semantic_sha_is_cosmetic_invariant():
    a = "Cortex XSIAM provides UEBA natively."
    b = "Cortex   XSIAM  provides   UEBA\nnatively."
    c = "<p>Cortex XSIAM provides UEBA natively.</p>"
    assert _semantic_sha(a) == _semantic_sha(b) == _semantic_sha(c)


def test_diff_cosmetic_only_change_marked_unchanged(tmp_path):
    """A whitespace-only modification reports byte=changed, sem=unchanged."""
    fix_a = tmp_path / "fix_a"
    fix_a.mkdir()
    (fix_a / "doc1.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam", "title": "T",
        "source_url": "https://x.example/d",
        "content": "Cortex XSIAM provides UEBA.",
    }), encoding="utf-8")
    fix_b = tmp_path / "fix_b"
    fix_b.mkdir()
    (fix_b / "doc1.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam", "title": "T",
        "source_url": "https://x.example/d",
        "content": "Cortex   XSIAM   provides    UEBA.",  # extra whitespace
    }), encoding="utf-8")

    src_a = SourceDefinition(
        source_id="src_a", label="A", base_url="https://x.example",
        fetcher_kind="mock", options={"fixture_root": str(fix_a)},
    )
    src_b = src_a.model_copy(update={
        "options": {"fixture_root": str(fix_b)},
    })

    docs_a = MockFetcher(fix_a).fetch(src_a, tmp_path / "la")
    snap_a = write_raw_snapshot("src1", docs_a, tmp_path / "sa")
    parsed_a, _ = parse_raw_snapshot(Path(snap_a.storage_path), tmp_path / "pa")

    docs_b = MockFetcher(fix_b).fetch(src_b, tmp_path / "lb")
    snap_b = write_raw_snapshot("src1", docs_b, tmp_path / "sb")
    parsed_b, _ = parse_raw_snapshot(Path(snap_b.storage_path), tmp_path / "pb")

    report = tmp_path / "report.md"
    summary = compute_diff(
        Path(parsed_b.storage_path), Path(parsed_a.storage_path), report,
    )
    assert summary.modifications == 1
    text = report.read_text()
    assert "cosmetic-only" in text or "unchanged (cosmetic only)" in text
    # The summary line accounts for the cosmetic/semantic split.
    assert "0 semantic, 1 cosmetic-only" in text


def test_diff_real_meaning_change_marked_semantic(tmp_path):
    """A change that adds new words reports both byte=changed AND
    semantic=changed."""
    fix_a = tmp_path / "fix_a"
    fix_a.mkdir()
    (fix_a / "doc1.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam", "title": "T",
        "source_url": "https://x.example/d",
        "content": "Cortex XSIAM provides UEBA.",
    }), encoding="utf-8")
    fix_b = tmp_path / "fix_b"
    fix_b.mkdir()
    (fix_b / "doc1.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam", "title": "T",
        "source_url": "https://x.example/d",
        "content": "Cortex XSIAM provides UEBA AND identity tracking.",
    }), encoding="utf-8")

    src_a = SourceDefinition(
        source_id="src_a", label="A", base_url="https://x.example",
        fetcher_kind="mock", options={"fixture_root": str(fix_a)},
    )
    src_b = src_a.model_copy(update={
        "options": {"fixture_root": str(fix_b)},
    })

    docs_a = MockFetcher(fix_a).fetch(src_a, tmp_path / "la")
    snap_a = write_raw_snapshot("src1", docs_a, tmp_path / "sa")
    parsed_a, _ = parse_raw_snapshot(Path(snap_a.storage_path), tmp_path / "pa")

    docs_b = MockFetcher(fix_b).fetch(src_b, tmp_path / "lb")
    snap_b = write_raw_snapshot("src1", docs_b, tmp_path / "sb")
    parsed_b, _ = parse_raw_snapshot(Path(snap_b.storage_path), tmp_path / "pb")

    report = tmp_path / "report.md"
    summary = compute_diff(
        Path(parsed_b.storage_path), Path(parsed_a.storage_path), report,
    )
    assert summary.modifications == 1
    text = report.read_text()
    assert "1 semantic" in text
    # No cosmetic-only entry
    assert "cosmetic-only) |" not in text or "unchanged" not in text.split("cosmetic-only", 1)[1] if "cosmetic-only" in text else True


# ─── GC ───────────────────────────────────────────────────────────


def _build_n_bundles(workspace, ledger, n):
    """Helper: run sync N times with slightly different content to
    create N distinct bundles."""
    bundle_ids = []
    for i in range(n):
        fix = workspace.root / f"fix-{i}"
        fix.mkdir(parents=True, exist_ok=True)
        (fix / f"d{i}.yaml").write_text(yaml.safe_dump({
            "product_id": "xsiam", "title": f"T{i}",
            "source_url": f"https://x.example/d{i}",
            "content": f"Cortex XSIAM doc number {i} content.",
        }), encoding="utf-8")
        ledger.register_source(SourceDefinition(
            source_id=f"src{i}", label=f"S{i}", base_url="https://x.example",
            fetcher_kind="mock", options={"fixture_root": str(fix)},
        ))
        engine = SyncEngine(
            workspace=workspace, ledger=ledger,
            manifest_schema_path=MANIFEST_SCHEMA,
        )
        out = engine.run_source(f"src{i}")
        bundle_ids.append(out["bundle_id"])
    return bundle_ids


def test_gc_requires_keep_active_flag(tmp_path):
    workspace = Workspace.at(tmp_path / "ws")
    with SyncLedger.open(workspace.ledger_path) as ledger:
        with pytest.raises(ValueError, match="--keep-active"):
            plan_gc(workspace=workspace, ledger=ledger,
                    keep_active=False, keep_latest=3)


def test_gc_keep_latest_preserves_n_most_recent(tmp_path):
    workspace = Workspace.at(tmp_path / "ws")
    with SyncLedger.open(workspace.ledger_path) as ledger:
        bundle_ids = _build_n_bundles(workspace, ledger, 5)
        # Keep 2 most recent; expect 3 to be marked for deletion.
        plan = plan_gc(
            workspace=workspace, ledger=ledger,
            keep_active=True, keep_latest=2,
        )
        assert len(plan.bundles_to_delete) == 3
        kept_ids = {b["bundle_id"] for b in ledger.list_bundles()[:2]}
        # The 2 most recent must be in the kept set
        for kid in kept_ids:
            assert kid not in {
                b["bundle_id"] for b in plan.bundles_to_delete
            }


def test_gc_never_deletes_active_bundle_even_with_keep_zero(tmp_path):
    """The active bundle is preserved even if --keep-latest=0."""
    workspace = Workspace.at(tmp_path / "ws")
    with SyncLedger.open(workspace.ledger_path) as ledger:
        bundle_ids = _build_n_bundles(workspace, ledger, 3)
        # Make the oldest bundle active.
        ledger.record_active_switch(bundle_ids[0], reason="install")
        # Hand-write active.txt as the engine would.
        workspace.active_marker.write_text(bundle_ids[0] + "\n",
                                           encoding="utf-8")
        plan = plan_gc(
            workspace=workspace, ledger=ledger,
            keep_active=True, keep_latest=0,
        )
        # All 3 bundles in the deletion candidates first; the active
        # one is filtered out, leaving 2 deletions.
        delete_ids = {b["bundle_id"] for b in plan.bundles_to_delete}
        assert bundle_ids[0] not in delete_ids  # active preserved
        assert bundle_ids[1] in delete_ids
        assert bundle_ids[2] in delete_ids


def test_gc_apply_deletes_files_and_ledger_rows(tmp_path):
    workspace = Workspace.at(tmp_path / "ws")
    with SyncLedger.open(workspace.ledger_path) as ledger:
        bundle_ids = _build_n_bundles(workspace, ledger, 3)
        plan = plan_gc(
            workspace=workspace, ledger=ledger,
            keep_active=True, keep_latest=1,
        )
        # 2 bundles + their parsed + their raw + their artifacts get deleted
        assert plan.total_deletions() > 0
        # Capture deletion targets BEFORE apply mutates the plan
        bundle_deletion_paths = [
            Path(b["storage_path"]) for b in plan.bundles_to_delete
        ]
        bundle_deletion_ids = [
            b["bundle_id"] for b in plan.bundles_to_delete
        ]
        counts = apply_gc(workspace, ledger, plan)
        assert counts["bundles"] == 2
        for d in bundle_deletion_paths:
            assert not d.exists()
        for bid in bundle_deletion_ids:
            assert ledger.get_bundle(bid) is None


def test_gc_preserves_referenced_parsed_via_kept_bundle(tmp_path):
    """A parsed_id not in the latest-N parsed list is still kept if a
    kept bundle references it."""
    workspace = Workspace.at(tmp_path / "ws")
    with SyncLedger.open(workspace.ledger_path) as ledger:
        bundle_ids = _build_n_bundles(workspace, ledger, 3)
        # Build extra parsed snapshots so the bundles' parsed IDs slip
        # out of the latest-N list.
        fix = workspace.root / "fix-extra"
        fix.mkdir(parents=True, exist_ok=True)
        for i in range(5):
            (fix / f"extra{i}.yaml").write_text(yaml.safe_dump({
                "product_id": "xsiam", "title": "T",
                "source_url": "https://x.example/d",
                "content": f"extra doc {i}",
            }), encoding="utf-8")
            ledger.register_source(SourceDefinition(
                source_id=f"extra{i}", label="X", base_url="https://x.example",
                fetcher_kind="mock", options={"fixture_root": str(fix)},
            ))
            engine = SyncEngine(
                workspace=workspace, ledger=ledger,
                manifest_schema_path=MANIFEST_SCHEMA,
            )
            engine.fetch(f"extra{i}")
            # Parse the new snapshot but DON'T build a bundle from it.
            raw_id = ledger.latest_raw_snapshot_for_source(f"extra{i}")
            engine.parse(raw_id)
            # Remove the empty source fixture before next loop iteration.
            (fix / f"extra{i}.yaml").unlink()

        # Now: there are 3 bundles each with their parsed_id, plus 5
        # bundle-less parsed snapshots. keep_latest=2 means we keep
        # the 2 most recent bundles and the 2 most recent parsed
        # snapshots — but parsed_ids that the kept bundles point at
        # must also be kept even if they're not in the top-2.
        plan = plan_gc(
            workspace=workspace, ledger=ledger,
            keep_active=True, keep_latest=2,
        )
        kept_parsed = set(plan.keep_referenced["parsed"])
        kept_bundle_ids = set(plan.keep_referenced["bundles"])
        # For every kept bundle, its parsed_id is in kept_parsed
        # (excluding synthetic 'imported:' parsed_ids, which our
        # locally-built bundles don't have).
        for bid in kept_bundle_ids:
            b = ledger.get_bundle(bid)
            assert b is not None
            assert b["parsed_id"] in kept_parsed, (
                f"bundle {bid} kept but its parsed {b['parsed_id']} "
                f"would be deleted"
            )
