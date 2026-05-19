"""RunPod execution adapter for heavy reindexing.

The contract is small enough to swap implementations:

  submit(job) -> remote_run_id        # upload payload, kick off
  poll(remote_run_id) -> RemoteStatus # one of pending/running/succeeded/failed
  fetch_result(remote_run_id) -> bytes # the artifact .tar.gz the remote produced

Implementations shipped here:

  LocalAdapter — does the build IN-PROCESS as if it were remote.
                 Useful for tests, dev loops, and environments
                 without RunPod credentials. The "remote run" is
                 just a local invocation of build_bundle_local().

  StubRunPodAdapter — placeholder that posts to a configurable
                 endpoint via the http_get fetcher pattern. Not
                 wired to the real RunPod API; deliberately
                 stubbed until credentials are available.

The real RunPod adapter goes here when we have credentials. The shape
of `RemoteBuildJob` is the contract both sides agree on.
"""
from __future__ import annotations

import json
import logging
import shutil
import tarfile
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import yaml

from cortex_ir.types import utcnow

from cortex_sync.builder import build_bundle_local
from cortex_sync.parser import read_parsed_snapshot
from cortex_sync.workspace import sha256_file


log = logging.getLogger(__name__)

RemoteStatus = Literal["pending", "running", "succeeded", "failed"]


@dataclass(frozen=True)
class RemoteBuildJob:
    """Payload sent to the remote builder."""
    parsed_id: str
    parsed_dir: Path
    builder_run_id: str
    diff_id: str | None
    diff_report_path: Path | None
    previous_bundle_id: str | None
    source_ids: list[str]


class RunPodAdapter(Protocol):
    def submit(self, job: RemoteBuildJob) -> str:
        ...

    def poll(self, remote_run_id: str) -> RemoteStatus:
        ...

    def fetch_result(self, remote_run_id: str) -> Path:
        """Returns local path to the downloaded artifact .tar.gz."""
        ...


# ─── LocalAdapter (offline fallback) ──────────────────────────────


class LocalAdapter:
    """Pretends to be RunPod by running the build locally.

    Real-world properties RunPod gives you:
      - separate process so a crash doesn't take down the local CLI
      - dedicated hardware so the build doesn't fight for resources
      - retryable: a failed submit can be re-submitted with the same id

    LocalAdapter doesn't deliver hardware isolation, but it preserves
    the API and the run-id semantics so the rest of the pipeline is
    indifferent. The integration tests use this adapter; production
    swaps in a real implementation.
    """

    def __init__(
        self, bundles_root: Path, artifacts_root: Path,
        manifest_schema_path: Path,
    ):
        self.bundles_root = Path(bundles_root)
        self.artifacts_root = Path(artifacts_root)
        self.manifest_schema_path = Path(manifest_schema_path)
        # Per-process job state (parallel to what a real backend stores).
        self._jobs: dict[str, dict] = {}

    def submit(self, job: RemoteBuildJob) -> str:
        remote_run_id = f"rp-{uuid.uuid4().hex[:12]}"
        self._jobs[remote_run_id] = {
            "job": job, "status": "running",
            "started_at": utcnow(),
            "artifact_path": None, "error": None,
        }
        try:
            _, chunks = read_parsed_snapshot(job.parsed_dir)
            bundle_id, bundle_dir = build_bundle_local(
                parsed_id=job.parsed_id,
                parsed_dir=job.parsed_dir,
                chunks=chunks,
                bundles_root=self.bundles_root,
                manifest_schema_path=self.manifest_schema_path,
                builder_run_id=job.builder_run_id,
                diff_id=job.diff_id,
                diff_report_path=job.diff_report_path,
                previous_bundle_id=job.previous_bundle_id,
                source_ids=job.source_ids,
                builder_started_at=utcnow(),
            )
            # Package the bundle into an artifact, which is what a
            # remote builder would normally upload back to us.
            from cortex_sync.packager import package_bundle
            artifact = package_bundle(bundle_dir, self.artifacts_root)
            self._jobs[remote_run_id].update({
                "status": "succeeded",
                "artifact_path": Path(artifact.storage_path),
                "bundle_id": bundle_id,
            })
        except Exception as e:  # noqa: BLE001 — surface via status, not raise
            log.exception("LocalAdapter build failed")
            self._jobs[remote_run_id]["status"] = "failed"
            self._jobs[remote_run_id]["error"] = repr(e)
        return remote_run_id

    def poll(self, remote_run_id: str) -> RemoteStatus:
        job = self._jobs.get(remote_run_id)
        if job is None:
            return "failed"
        return job["status"]  # type: ignore[return-value]

    def fetch_result(self, remote_run_id: str) -> Path:
        job = self._jobs.get(remote_run_id)
        if job is None:
            raise FileNotFoundError(
                f"no such remote run: {remote_run_id}"
            )
        if job["status"] != "succeeded":
            raise RuntimeError(
                f"remote run {remote_run_id} not succeeded "
                f"(status={job['status']}, error={job['error']!r})"
            )
        return job["artifact_path"]

    def wait_for(
        self, remote_run_id: str, *,
        poll_interval_s: float = 1.0, timeout_s: float = 600.0,
    ) -> RemoteStatus:
        """Block until the remote run reaches a terminal state."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            status = self.poll(remote_run_id)
            if status in ("succeeded", "failed"):
                return status
            time.sleep(poll_interval_s)
        return "failed"


# ─── StubRunPodAdapter ────────────────────────────────────────────


class StubRunPodAdapter:
    """Placeholder for a real RunPod implementation.

    Until credentials are wired, every submit() raises NotImplementedError.
    The shape exists so configuration sites + CLI can reference it.
    """

    def __init__(self, api_key: str | None = None, pod_id: str | None = None):
        self.api_key = api_key
        self.pod_id = pod_id

    def submit(self, job: RemoteBuildJob) -> str:
        raise NotImplementedError(
            "StubRunPodAdapter has no real RunPod integration yet. "
            "Set runpod_adapter='local' in the workspace config or "
            "wire a real implementation in cortex_sync.runpod."
        )

    def poll(self, remote_run_id: str) -> RemoteStatus:
        return "failed"

    def fetch_result(self, remote_run_id: str) -> Path:
        raise NotImplementedError
