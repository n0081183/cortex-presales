"""Real RunPod adapter for heavy reindexing.

Implements the same Protocol as LocalAdapter (submit/poll/fetch_result)
but talks to a real RunPod-style HTTP API. Two production realities
the design accommodates:

  1. Payloads are large (parsed snapshots + chunks.jsonl can be hundreds
     of MB). Sending them in-band with the job request is impractical.
     We upload the payload tarball to object storage first, then submit
     a job that just contains the URL plus a small config blob.

  2. Artifacts come back the same way — the container PUTs the result
     tarball to a presigned URL the adapter generates, and the job
     status response carries the URL where we can GET it.

The HTTP shape modelled here mirrors RunPod's serverless API:

    POST   {base}/v2/{endpoint_id}/run         → {id, status}
    GET    {base}/v2/{endpoint_id}/status/{id} → {status, output?, error?}

For payload + artifact transfer we assume a presigned-URL pattern via
a separate object-storage layer. The adapter delegates the actual PUT
and GET to a Transport object so tests can plug in an in-memory store.

This file deliberately uses stdlib `urllib` — no `requests` dependency
to keep the runtime install thin.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from cortex_ir.types import utcnow

from cortex_sync.runpod import RemoteBuildJob, RemoteStatus


log = logging.getLogger(__name__)


# ─── Transport (payload / artifact storage) ───────────────────────


class Transport(Protocol):
    """Object-storage abstraction for payload upload + artifact fetch.

    Real deployments use S3/R2/GCS via presigned URLs. Tests use the
    InMemoryTransport which is just a dict.
    """

    def upload(self, key: str, data: bytes) -> str:
        """Upload bytes; return a URL the remote can GET to retrieve."""
        ...

    def download(self, url: str) -> bytes:
        """Download bytes from a URL the remote uploaded to."""
        ...


class HttpTransport:
    """Production transport: PUT to a presigned URL, GET to download.

    The adapter doesn't know the secrets of the storage layer. The
    operator supplies an `url_signer` callable that takes a key and
    returns (upload_url, download_url). For S3 this is a presigned-
    URL pair; for R2/GCS the equivalent.
    """

    def __init__(self, url_signer):
        # url_signer: Callable[[str], tuple[str, str]]
        self.url_signer = url_signer

    def upload(self, key: str, data: bytes) -> str:
        upload_url, download_url = self.url_signer(key)
        req = urllib.request.Request(
            upload_url, data=data, method="PUT",
            headers={"Content-Type": "application/octet-stream"},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            if resp.status not in (200, 201, 204):
                raise RuntimeError(
                    f"upload to {upload_url} returned {resp.status}"
                )
        return download_url

    def download(self, url: str) -> bytes:
        with urllib.request.urlopen(url, timeout=60) as resp:
            return resp.read()


# ─── Adapter ──────────────────────────────────────────────────────


@dataclass
class RunPodApiConfig:
    """Configuration for a real RunPod adapter.

    `base_url`            base of the RunPod API (e.g. https://api.runpod.ai)
    `endpoint_id`         RunPod serverless endpoint ID (configured per-pod)
    `api_key`             bearer token; can also come from $RUNPOD_API_KEY
    `image_or_template`   container image / template the endpoint runs.
                          Informational here; the endpoint itself
                          determines what gets run.
    `request_timeout_s`   per-HTTP-request timeout (default 30s)
    `transport_spec`      Optional dict consumed by signers.make_transport()
                          to lazily build a Transport. If omitted, the
                          caller supplies a pre-built Transport to the
                          adapter directly.
    """
    base_url: str
    endpoint_id: str
    api_key: str
    image_or_template: str = "cortex-presales-builder:latest"
    request_timeout_s: int = 30
    transport_spec: dict | None = None


class RunPodApiAdapter:
    """Real RunPod adapter.

    Lifecycle:
      submit(job)         POST /run with payload-url + config blob
      poll(rid)           GET /status/{rid}
      fetch_result(rid)   download artifact via transport using
                          the URL returned in the COMPLETED status.

    All HTTP calls go through `_http()` which centralizes auth +
    timeout + JSON decode. Network failures (connection reset,
    timeout) are mapped to the "failed" status so the orchestrator
    treats them like any other build failure.
    """

    def __init__(
        self, config: RunPodApiConfig, transport: Transport | None = None,
    ):
        self.config = config
        if transport is None:
            if config.transport_spec is None:
                raise ValueError(
                    "RunPodApiAdapter needs either a Transport instance "
                    "or RunPodApiConfig.transport_spec to build one"
                )
            # Lazy import to avoid the signers module pulling boto3 at
            # adapter-construction time when nobody needs S3.
            from cortex_sync.signers import make_transport
            transport = make_transport(config.transport_spec)
        self.transport = transport
        # Per-process cache of submitted jobs. Maps remote_run_id ->
        # (artifact_url_when_completed). The status comes from the
        # server on each poll, but we cache the artifact URL once we
        # see COMPLETED so fetch_result doesn't need to re-poll.
        self._artifact_urls: dict[str, str] = {}

    # ─── Protocol methods ─────────────────────────────────────────

    def submit(self, job: RemoteBuildJob) -> str:
        # 1. Tarball the parsed snapshot in-memory.
        payload_tarball = self._build_payload_tarball(job)
        # 2. Upload payload to object storage.
        payload_key = (
            f"payloads/{job.parsed_id}/{uuid.uuid4().hex[:8]}.tar.gz"
        )
        payload_url = self.transport.upload(payload_key, payload_tarball)
        # 3. POST the job to RunPod.
        body = {
            "input": {
                "kind": "build_bundle",
                "image": self.config.image_or_template,
                "payload_url": payload_url,
                "config": {
                    "parsed_id": job.parsed_id,
                    "builder_run_id": job.builder_run_id,
                    "diff_id": job.diff_id,
                    "previous_bundle_id": job.previous_bundle_id,
                    "source_ids": job.source_ids,
                },
                # The container will upload the artifact to this key.
                # The presigned URL is generated on demand by the
                # transport when the container PUTs.
                "artifact_key": (
                    f"artifacts/{job.parsed_id}/{uuid.uuid4().hex[:8]}.tar.gz"
                ),
            },
        }
        resp = self._http(
            "POST", f"/v2/{self.config.endpoint_id}/run", body=body,
        )
        if "id" not in resp:
            raise RuntimeError(f"RunPod submit gave no id: {resp!r}")
        return resp["id"]

    def poll(self, remote_run_id: str) -> RemoteStatus:
        try:
            resp = self._http(
                "GET",
                f"/v2/{self.config.endpoint_id}/status/{remote_run_id}",
            )
        except urllib.error.URLError as e:
            log.warning("RunPod poll network failure: %r", e)
            return "failed"
        return self._map_status(resp, remote_run_id)

    def fetch_result(self, remote_run_id: str) -> Path:
        artifact_url = self._artifact_urls.get(remote_run_id)
        if artifact_url is None:
            # Poll once more to catch the URL.
            resp = self._http(
                "GET",
                f"/v2/{self.config.endpoint_id}/status/{remote_run_id}",
            )
            self._map_status(resp, remote_run_id)
            artifact_url = self._artifact_urls.get(remote_run_id)
        if artifact_url is None:
            raise RuntimeError(
                f"no artifact URL available for run {remote_run_id} "
                f"(status not COMPLETED?)"
            )
        data = self.transport.download(artifact_url)
        # Materialize to a temp file the orchestrator can consume.
        fd, tmp = tempfile.mkstemp(
            prefix=f"runpod-{remote_run_id}-", suffix=".tar.gz",
        )
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return Path(tmp)

    def wait_for(
        self, remote_run_id: str, *,
        poll_interval_s: float = 5.0, timeout_s: float = 1800.0,
    ) -> RemoteStatus:
        """Block until terminal or timeout. timeout_s is wall-clock."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            status = self.poll(remote_run_id)
            if status in ("succeeded", "failed"):
                return status
            time.sleep(poll_interval_s)
        log.warning(
            "RunPod wait_for timed out after %.0fs (run=%s)",
            timeout_s, remote_run_id,
        )
        return "failed"

    # ─── Internals ────────────────────────────────────────────────

    def _http(
        self, method: str, path: str, body: dict | None = None,
    ) -> dict:
        url = self.config.base_url.rstrip("/") + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url, data=data, method=method,
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(
            req, timeout=self.config.request_timeout_s,
        ) as resp:
            raw = resp.read()
        return json.loads(raw) if raw else {}

    def _map_status(
        self, resp: dict, remote_run_id: str,
    ) -> RemoteStatus:
        """RunPod's status vocabulary differs from ours; normalize."""
        raw = (resp.get("status") or "").upper()
        if raw in ("IN_QUEUE", "PENDING"):
            return "pending"
        if raw in ("IN_PROGRESS", "RUNNING"):
            return "running"
        if raw == "COMPLETED":
            # Output payload carries the artifact URL.
            output = resp.get("output") or {}
            artifact_url = output.get("artifact_url")
            if artifact_url:
                self._artifact_urls[remote_run_id] = artifact_url
            return "succeeded"
        # FAILED, CANCELLED, TIMED_OUT, anything else
        return "failed"

    def _build_payload_tarball(self, job: RemoteBuildJob) -> bytes:
        """Tar the parsed snapshot directory into bytes.

        The container expects the tarball to contain a `parsed/` top-
        level directory matching the parsed_dir's layout.
        """
        import io
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for entry in sorted(Path(job.parsed_dir).rglob("*")):
                if entry.is_file():
                    tf.add(
                        entry,
                        arcname=f"parsed/{entry.relative_to(job.parsed_dir)}",
                    )
        return buf.getvalue()


# ─── In-memory transport (tests only) ─────────────────────────────


class InMemoryTransport:
    """Backing store for tests. Maps key → bytes. URLs are
    `memory://<key>` strings."""

    def __init__(self):
        self.store: dict[str, bytes] = {}
        self.uploaded_keys: list[str] = []

    def upload(self, key: str, data: bytes) -> str:
        self.store[key] = data
        self.uploaded_keys.append(key)
        return f"memory://{key}"

    def download(self, url: str) -> bytes:
        if not url.startswith("memory://"):
            raise ValueError(f"InMemoryTransport got non-memory URL: {url!r}")
        key = url[len("memory://"):]
        if key not in self.store:
            raise FileNotFoundError(f"no such key: {key}")
        return self.store[key]
