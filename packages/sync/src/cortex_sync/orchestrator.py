"""SyncEngine — high-level orchestration of the SYNC pipeline.

Wraps the lower-level fetcher / parser / differ / builder / packager
modules and journals every step in the SyncLedger. Designed for two
modes:

  run_source(source_id) — full pipeline fetch → parse → diff → build
                          → package. The default flow for "I just
                          want fresh docs indexed locally".

  reindex(parsed_id, adapter='local'|'runpod') — re-build from an
                          existing parsed snapshot. Used to retry a
                          failed build, change embedders, or offload
                          to RunPod after a fetch+parse on a small
                          local machine.

Both modes are idempotent. Each step calls `ledger.run()` which
journals a `started → succeeded/failed` row. A re-run on the same
content finds the existing output by content-addressed ID and
short-circuits via `skip_run()`.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from cortex_ir.types import utcnow

from cortex_sync.builder import build_bundle_local
from cortex_sync.differ import compute_diff
from cortex_sync.fetchers import Fetcher, make_fetcher
from cortex_sync.ir import (
    ArtifactRecord, DiffSummary, ParsedSnapshot, RawSnapshot,
    SourceDefinition,
)
from cortex_sync.ledger import SyncLedger
from cortex_sync.packager import (
    ImportError_, import_artifact, package_bundle, read_active,
    write_active,
)
from cortex_sync.parser import parse_raw_snapshot, read_parsed_snapshot
from cortex_sync.runpod import LocalAdapter, RemoteBuildJob, RunPodAdapter
from cortex_sync.snapshots import write_raw_snapshot
from cortex_sync.workspace import Workspace


log = logging.getLogger(__name__)


class SyncEngine:
    """All-in-one orchestration. Holds workspace + ledger + adapters.

    Manifest schema path is needed because the builder writes a fresh
    manifest.sqlite per bundle — that schema lives under the corpus
    package and we pass its path through rather than re-import it.
    """

    def __init__(
        self,
        workspace: Workspace,
        ledger: SyncLedger,
        manifest_schema_path: Path,
        fetcher_factory: Callable[[SourceDefinition], Fetcher] = make_fetcher,
        runpod_adapter: RunPodAdapter | None = None,
    ):
        self.workspace = workspace
        self.ledger = ledger
        self.manifest_schema_path = Path(manifest_schema_path)
        self.fetcher_factory = fetcher_factory
        # Default to LocalAdapter so reindex --remote local works
        # out of the box without any extra wiring.
        self.runpod_adapter = runpod_adapter or LocalAdapter(
            bundles_root=workspace.bundles_root,
            artifacts_root=workspace.artifacts_root,
            manifest_schema_path=self.manifest_schema_path,
        )

    # ─── Stage primitives ─────────────────────────────────────────

    def fetch(self, source_id: str) -> RawSnapshot:
        """Stage 1: pull docs from upstream → raw snapshot on disk."""
        source = self.ledger.get_source(source_id)
        if source is None:
            raise ValueError(f"unknown source: {source_id!r}")
        if not source.enabled:
            raise RuntimeError(f"source disabled: {source_id!r}")

        import shutil
        import tempfile
        import yaml

        with self.ledger.run("fetch", source_id=source_id) as run_id:
            fetcher = self.fetcher_factory(source)
            source_dir = self.workspace.source_dir(source_id)
            scratch_log = source_dir / f".fetch-{run_id}.log"
            docs = fetcher.fetch(source, scratch_log)
            # Write into a scratch dir so we can compute the
            # content-addressed snapshot_id before committing.
            scratch = Path(tempfile.mkdtemp(
                prefix=".fetch-", dir=str(source_dir),
            ))
            try:
                snapshot = write_raw_snapshot(
                    source_id=source_id, docs=docs,
                    snapshot_dir=scratch, sync_log_path=scratch_log,
                )
                final_dir = (
                    source_dir / "snapshots" / snapshot.snapshot_id
                )
                # Idempotency: identical content → reuse existing dir.
                existing = self.ledger.get_raw_snapshot(snapshot.snapshot_id)
                if existing and (Path(existing["storage_path"]) /
                                 "snapshot.yaml").exists():
                    return snapshot.model_copy(update={
                        "storage_path": existing["storage_path"],
                    })
                # Commit the scratch dir as the final.
                final_dir.parent.mkdir(parents=True, exist_ok=True)
                if final_dir.exists():
                    shutil.rmtree(final_dir)
                shutil.move(str(scratch), str(final_dir))
                scratch = None  # do not clean up after move
                final_log = final_dir / "fetch.log"
                if scratch_log.exists():
                    shutil.move(str(scratch_log), str(final_log))
                snapshot = snapshot.model_copy(update={
                    "storage_path": str(final_dir),
                    "sync_log_path": (
                        str(final_log) if final_log.exists() else None
                    ),
                })
                # Rewrite snapshot.yaml so storage_path is correct.
                (final_dir / "snapshot.yaml").write_text(
                    yaml.safe_dump(snapshot.model_dump(mode="json"),
                                   sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
                self.ledger.record_raw_snapshot(snapshot)
                return snapshot
            finally:
                if scratch is not None and scratch.exists():
                    shutil.rmtree(scratch, ignore_errors=True)

    def parse(self, snapshot_id: str) -> ParsedSnapshot:
        """Stage 2: raw snapshot → parsed snapshot."""
        raw = self.ledger.get_raw_snapshot(snapshot_id)
        if raw is None:
            raise ValueError(f"unknown raw snapshot: {snapshot_id!r}")

        import shutil
        import tempfile
        import yaml

        with self.ledger.run("parse") as run_id:
            parsed_root = self.workspace.root / "parsed"
            parsed_root.mkdir(exist_ok=True)
            scratch = Path(tempfile.mkdtemp(
                prefix=".parse-", dir=str(parsed_root),
            ))
            try:
                snapshot, _chunks = parse_raw_snapshot(
                    Path(raw["storage_path"]), scratch,
                )
                final = parsed_root / snapshot.parsed_id
                existing = self.ledger.get_parsed_snapshot(snapshot.parsed_id)
                if existing and (Path(existing["storage_path"]) /
                                 "parsed.yaml").exists():
                    return snapshot.model_copy(update={
                        "storage_path": existing["storage_path"],
                    })
                if final.exists():
                    shutil.rmtree(final)
                shutil.move(str(scratch), str(final))
                scratch = None
                snapshot = snapshot.model_copy(update={
                    "storage_path": str(final),
                })
                (final / "parsed.yaml").write_text(
                    yaml.safe_dump(snapshot.model_dump(mode="json"),
                                   sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
                self.ledger.record_parsed_snapshot(snapshot)
                return snapshot
            finally:
                if scratch is not None and scratch.exists():
                    shutil.rmtree(scratch, ignore_errors=True)

    def diff(
        self, new_parsed_id: str, old_parsed_id: str | None = None,
    ) -> DiffSummary:
        """Stage 3: compare two parsed snapshots → change report."""
        new = self.ledger.get_parsed_snapshot(new_parsed_id)
        if new is None:
            raise ValueError(f"unknown parsed snapshot: {new_parsed_id!r}")
        old = (
            self.ledger.get_parsed_snapshot(old_parsed_id)
            if old_parsed_id else None
        )
        with self.ledger.run("diff") as run_id:
            new_dir = Path(new["storage_path"])
            old_dir = Path(old["storage_path"]) if old else None
            report_path = new_dir / "change_report.md"
            summary = compute_diff(new_dir, old_dir, report_path)
            self.ledger.record_diff(summary)
            return summary

    def build(
        self, parsed_id: str, diff_id: str | None = None,
        adapter: str = "local",
    ) -> str:
        """Stage 4: parsed snapshot → bundle.

        adapter='local' builds in-process.
        adapter='runpod' delegates to self.runpod_adapter.
        Returns the bundle_id.
        """
        parsed = self.ledger.get_parsed_snapshot(parsed_id)
        if parsed is None:
            raise ValueError(f"unknown parsed snapshot: {parsed_id!r}")
        diff = self.ledger.get_diff_by_id(diff_id) if diff_id else None
        parsed_dir = Path(parsed["storage_path"])
        diff_report = (
            Path(diff["report_path"]) if diff else None
        )
        # Track previous bundle for provenance.previous_bundle_id
        bundles = self.ledger.list_bundles()
        previous_bundle_id = bundles[0]["bundle_id"] if bundles else None

        with self.ledger.run(
            "build", payload={"adapter": adapter, "parsed_id": parsed_id},
        ) as run_id:
            if adapter == "local":
                _, chunks = read_parsed_snapshot(parsed_dir)
                bundle_id, bundle_dir = build_bundle_local(
                    parsed_id=parsed_id,
                    parsed_dir=parsed_dir,
                    chunks=chunks,
                    bundles_root=self.workspace.bundles_root,
                    manifest_schema_path=self.manifest_schema_path,
                    builder_run_id=run_id,
                    diff_id=diff_id,
                    diff_report_path=diff_report,
                    previous_bundle_id=previous_bundle_id,
                    source_ids=self._source_ids_for_parsed(parsed_id),
                    builder_started_at=utcnow(),
                )
                self._record_bundle(
                    bundle_id, bundle_dir, parsed_id, diff_id,
                    "local", run_id,
                )
                return bundle_id
            if adapter == "runpod":
                job = RemoteBuildJob(
                    parsed_id=parsed_id, parsed_dir=parsed_dir,
                    builder_run_id=run_id, diff_id=diff_id,
                    diff_report_path=diff_report,
                    previous_bundle_id=previous_bundle_id,
                    source_ids=self._source_ids_for_parsed(parsed_id),
                )
                remote_run_id = self.runpod_adapter.submit(job)
                # LocalAdapter is sync; real RunPod would be async.
                status = self.runpod_adapter.poll(remote_run_id)
                if hasattr(self.runpod_adapter, "wait_for"):
                    status = self.runpod_adapter.wait_for(remote_run_id)
                if status != "succeeded":
                    raise RuntimeError(
                        f"runpod build failed: remote_run_id={remote_run_id} "
                        f"status={status}"
                    )
                # The remote returns an artifact .tar.gz; import it.
                artifact_path = self.runpod_adapter.fetch_result(remote_run_id)
                bundle_dir = import_artifact(
                    artifact_path, expected_sha256=None,
                    bundles_root=self.workspace.bundles_root,
                )
                bundle_id = bundle_dir.name
                self._record_bundle(
                    bundle_id, bundle_dir, parsed_id, diff_id,
                    "runpod", remote_run_id,
                )
                return bundle_id
            raise ValueError(f"unknown adapter: {adapter!r}")

    def package(self, bundle_id: str) -> ArtifactRecord:
        """Stage 5: bundle → .tar.gz artifact."""
        b = self.ledger.get_bundle(bundle_id)
        if b is None:
            raise ValueError(f"unknown bundle: {bundle_id!r}")
        with self.ledger.run("package",
                             payload={"bundle_id": bundle_id}) as run_id:
            art = package_bundle(
                Path(b["storage_path"]), self.workspace.artifacts_root,
            )
            self.ledger.record_artifact(art)
            return art

    def import_(
        self, artifact_path: Path, expected_sha256: str | None = None,
    ) -> str:
        """Stage 6: artifact → installed bundle in workspace.

        Records both the bundle and an active_history row (reason=install).
        Returns the bundle_id.
        """
        with self.ledger.run("import",
                             payload={"path": str(artifact_path)}) as run_id:
            bundle_dir = import_artifact(
                Path(artifact_path), expected_sha256,
                bundles_root=self.workspace.bundles_root,
            )
            bundle_id = bundle_dir.name
            # The imported bundle may not yet have a ledger row if it
            # was built elsewhere. Inspect manifest.yaml + provenance.
            self._adopt_imported_bundle(bundle_id, bundle_dir)
            # Note: import does NOT auto-switch active. Operator
            # explicitly calls `switch` to flip.
            return bundle_id

    def switch(self, bundle_id: str) -> str:
        """Stage 7: change active bundle. Atomic."""
        b = self.ledger.get_bundle(bundle_id)
        if b is None:
            raise ValueError(f"unknown bundle: {bundle_id!r}")
        with self.ledger.run("switch",
                             payload={"bundle_id": bundle_id}) as run_id:
            write_active(self.workspace.active_marker, bundle_id)
            self.ledger.record_active_switch(bundle_id, reason="switch")
            return bundle_id

    def rollback(self) -> str:
        """Stage 8: switch back to the previously-active bundle."""
        prev = self.ledger.previous_active()
        if prev is None:
            raise RuntimeError(
                "no previous active bundle to roll back to"
            )
        with self.ledger.run("rollback",
                             payload={"target_bundle": prev.bundle_id}) as run_id:
            write_active(self.workspace.active_marker, prev.bundle_id)
            self.ledger.record_active_switch(
                prev.bundle_id, reason="rollback",
            )
            return prev.bundle_id

    # ─── High-level pipelines ─────────────────────────────────────

    def run_source(self, source_id: str) -> dict:
        """Full pipeline for one source: fetch → parse → diff → build
        → package. Returns a dict with all the produced IDs.

        Side effect: emits notifications via the workspace's notify.yaml
        when the diff crosses the configured semantic-change threshold.
        The emit is fire-and-forget — webhook failures cannot stall the
        pipeline (1s budget per send, dropped on slow).
        """
        raw = self.fetch(source_id)
        parsed = self.parse(raw.snapshot_id)
        # For diff, use the most recent parsed snapshot OTHER than this one.
        prior = self._previous_parsed_for_source(source_id, raw.snapshot_id)
        summary = self.diff(parsed.parsed_id, prior)
        # Diff-threshold notification (post-diff so the diff row is
        # already in the ledger and the report file exists on disk).
        self._maybe_notify_diff(summary.diff_id)
        bundle_id = self.build(parsed.parsed_id, summary.diff_id, adapter="local")
        artifact = self.package(bundle_id)
        return {
            "raw_snapshot_id": raw.snapshot_id,
            "parsed_id": parsed.parsed_id,
            "diff_id": summary.diff_id,
            "bundle_id": bundle_id,
            "artifact_id": artifact.artifact_id,
            "artifact_path": artifact.storage_path,
        }

    def _maybe_notify_diff(self, diff_id: str) -> None:
        """Best-effort notification emit. Failures are swallowed —
        the Notifier itself is async-safe but module import could
        fail in environments without yaml etc; we never propagate."""
        try:
            from cortex_sync.notify import Notifier, load_notify_config
            cfg = load_notify_config(self.workspace)
            if not cfg.enabled:
                return
            diff_row = self.ledger.get_diff_by_id(diff_id)
            if diff_row is None:
                return
            with Notifier(self.workspace, self.ledger, config=cfg) as n:
                n.notify_diff_semantic_threshold(diff_row)
        except Exception:  # noqa: BLE001
            log.exception("inline diff notification failed; ignoring")

    def reindex(
        self, parsed_id: str, adapter: str = "local",
        diff_id: str | None = None,
    ) -> str:
        """Re-run only the build → package stages for a parsed snapshot.

        Use cases:
          - Initial build failed; retry after fix
          - Embedder upgraded; rebuild same parsed snapshot with new model
          - Move from local CPU build to RunPod GPU build
        """
        bundle_id = self.build(parsed_id, diff_id=diff_id, adapter=adapter)
        self.package(bundle_id)
        return bundle_id

    # ─── Helpers ──────────────────────────────────────────────────

    def _source_ids_for_parsed(self, parsed_id: str) -> list[str]:
        parsed = self.ledger.get_parsed_snapshot(parsed_id)
        if parsed is None:
            return []
        raw = self.ledger.get_raw_snapshot(parsed["raw_snapshot_id"])
        return [raw["source_id"]] if raw else []

    def _previous_parsed_for_source(
        self, source_id: str, current_raw_snapshot: str,
    ) -> str | None:
        """Find the most recent parsed_id from a DIFFERENT raw snapshot
        of the same source. Used as the diff baseline."""
        all_parsed = self.ledger._conn.execute(  # noqa: SLF001
            "SELECT p.parsed_id FROM parsed_snapshots p "
            "JOIN raw_snapshots r ON p.raw_snapshot_id = r.snapshot_id "
            "WHERE r.source_id = ? AND r.snapshot_id != ? "
            "ORDER BY p.parsed_at DESC LIMIT 1",
            (source_id, current_raw_snapshot),
        ).fetchone()
        return all_parsed["parsed_id"] if all_parsed else None

    def _record_bundle(
        self, bundle_id: str, bundle_dir: Path, parsed_id: str,
        diff_id: str | None, kind: str, builder_run_id: str,
    ) -> None:
        # Load metrics from manifest.yaml
        import yaml
        with open(bundle_dir / "manifest.yaml", encoding="utf-8") as f:
            ibm = yaml.safe_load(f)
        sha = (bundle_dir / "bundle.sha256").read_text().strip()
        self.ledger.record_bundle(
            bundle_id=bundle_id, parsed_id=parsed_id, diff_id=diff_id,
            builder_kind=kind, builder_run_id=builder_run_id,
            embedding_model_id=ibm["embedding_model_id"],
            embedding_model_sha=ibm["embedding_model_sha"],
            chunk_count=ibm["chunk_count"],
            document_count=ibm["document_count"],
            bundle_sha256=sha,
            storage_path=str(bundle_dir),
        )

    def _adopt_imported_bundle(
        self, bundle_id: str, bundle_dir: Path,
    ) -> None:
        """Register an imported bundle in the local ledger.

        For bundles built elsewhere we don't have a parsed_id locally,
        so we record the manifest fields and leave parsed_id as a
        synthetic 'imported:<bundle_id>' marker.
        """
        if self.ledger.get_bundle(bundle_id):
            return
        import yaml
        with open(bundle_dir / "manifest.yaml", encoding="utf-8") as f:
            ibm = yaml.safe_load(f)
        sha = (bundle_dir / "bundle.sha256").read_text().strip()
        self.ledger.record_bundle(
            bundle_id=bundle_id,
            parsed_id=f"imported:{bundle_id}",  # synthetic marker
            diff_id=None,
            builder_kind="local",  # canonical for imported-from-elsewhere
            builder_run_id="imported",
            embedding_model_id=ibm["embedding_model_id"],
            embedding_model_sha=ibm["embedding_model_sha"],
            chunk_count=ibm["chunk_count"],
            document_count=ibm["document_count"],
            bundle_sha256=sha,
            storage_path=str(bundle_dir),
        )
        # Imported bundles count as an active_history 'install' so a
        # subsequent rollback has a target.
        self.ledger.record_active_switch(bundle_id, reason="install")
