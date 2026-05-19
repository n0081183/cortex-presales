"""Remote-side container entrypoint.

This module runs INSIDE the RunPod container, not on the operator's
laptop. The container's entrypoint should be effectively:

    python -m cortex_sync.runpod_container

What it expects in the environment (set by RunPod from the job input):

    JOB_CONFIG_JSON         JSON blob: parsed_id, builder_run_id,
                            diff_id, previous_bundle_id, source_ids
    PAYLOAD_URL             URL to GET the parsed-snapshot tarball
    ARTIFACT_UPLOAD_URL     URL to PUT the resulting artifact tarball
    MANIFEST_SCHEMA_PATH    path to manifest.sql (baked into image)
    EMBEDDING_MODEL_ID      override for the embedder (default: tfidf-stand-in)
    EMBEDDING_MODEL_SHA     SHA of the embedder model (default sentinel)

What it produces:

    Uploads the artifact .tar.gz to ARTIFACT_UPLOAD_URL.
    Writes a JSON status to /tmp/runpod_output.json with the
    artifact URL the operator can fetch (the RunPod runtime
    reads this and includes it in the COMPLETED status response).

Failure mode: any exception is caught at the top level; the status
file records `status: failed` with the exception repr so the API
returns FAILED rather than the job hanging.

For testing locally without a real RunPod container, see
`run_remote_build_locally()` below — same code path, but takes
explicit args + uses an InMemoryTransport.
"""
from __future__ import annotations

import io
import json
import logging
import os
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from cortex_ir.types import utcnow


log = logging.getLogger(__name__)


def _http_get(url: str) -> bytes:
    """Stdlib GET with timeout."""
    with urllib.request.urlopen(url, timeout=120) as resp:
        return resp.read()


def _http_put(url: str, data: bytes) -> None:
    """Stdlib PUT with timeout."""
    req = urllib.request.Request(
        url, data=data, method="PUT",
        headers={"Content-Type": "application/octet-stream"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        if resp.status not in (200, 201, 204):
            raise RuntimeError(
                f"PUT to {url} returned {resp.status}"
            )


def _extract_payload(tarball: bytes, dest: Path) -> Path:
    """Extract a payload tarball; return the parsed_dir inside it."""
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tf:
        # Safety filter: refuse path-escape entries.
        for member in tf.getmembers():
            if member.name.startswith("/") or ".." in Path(member.name).parts:
                raise RuntimeError(f"unsafe tar entry: {member.name!r}")
        tf.extractall(dest, filter="data")
    parsed_dir = dest / "parsed"
    if not parsed_dir.is_dir():
        raise RuntimeError(
            f"payload tarball missing top-level 'parsed/' dir"
        )
    return parsed_dir


def _build_remote(
    config: dict,
    payload_bytes: bytes,
    upload_url: str,
    manifest_schema_path: Path,
    work_dir: Path,
    *,
    http_put=None,
) -> dict:
    """Core remote-side flow. Pure of network for testability:
    pass http_put=None to skip the upload step (returns artifact path
    inside the work_dir instead)."""
    from cortex_sync.builder import build_bundle_local
    from cortex_sync.packager import package_bundle
    from cortex_sync.parser import read_parsed_snapshot

    started_at = utcnow()
    # 1. Extract the parsed snapshot tarball.
    extracted = work_dir / "extracted"
    parsed_dir = _extract_payload(payload_bytes, extracted)

    # 2. Read the parsed snapshot + chunks.
    parsed_snapshot, chunks = read_parsed_snapshot(parsed_dir)

    # 3. Build the bundle locally INSIDE the container. Note that
    #    "local" here means "in-process on this remote host", which
    #    is exactly what we want — the heavy lifting (embedder run)
    #    happens here on whatever hardware the pod offers.
    bundles_root = work_dir / "bundles"
    bundles_root.mkdir(exist_ok=True)
    bundle_id, bundle_dir = build_bundle_local(
        parsed_id=config["parsed_id"],
        parsed_dir=parsed_dir,
        chunks=chunks,
        bundles_root=bundles_root,
        manifest_schema_path=manifest_schema_path,
        builder_run_id=config["builder_run_id"],
        diff_id=config.get("diff_id"),
        diff_report_path=None,  # change_report was written upstream
        previous_bundle_id=config.get("previous_bundle_id"),
        source_ids=config.get("source_ids", []),
        builder_started_at=started_at,
    )

    # 4. Package.
    artifacts_root = work_dir / "artifacts"
    artifacts_root.mkdir(exist_ok=True)
    artifact = package_bundle(bundle_dir, artifacts_root)

    # 5. Upload.
    artifact_path = Path(artifact.storage_path)
    if http_put is not None:
        http_put(upload_url, artifact_path.read_bytes())

    return {
        "status": "succeeded",
        "bundle_id": bundle_id,
        "artifact_id": artifact.artifact_id,
        "artifact_url": upload_url,
        "artifact_sha256": artifact.content_sha256,
        "artifact_size": artifact.size_bytes,
        "artifact_path": str(artifact_path),
    }


def main() -> int:
    """Container entrypoint. Read env, fetch payload, build, upload."""
    logging.basicConfig(level=logging.INFO)
    try:
        config = json.loads(os.environ["JOB_CONFIG_JSON"])
        payload_url = os.environ["PAYLOAD_URL"]
        upload_url = os.environ["ARTIFACT_UPLOAD_URL"]
        manifest_schema = Path(os.environ["MANIFEST_SCHEMA_PATH"])
        payload_bytes = _http_get(payload_url)
        with tempfile.TemporaryDirectory(prefix="runpod-work-") as wd:
            result = _build_remote(
                config=config,
                payload_bytes=payload_bytes,
                upload_url=upload_url,
                manifest_schema_path=manifest_schema,
                work_dir=Path(wd),
                http_put=_http_put,
            )
        Path("/tmp/runpod_output.json").write_text(
            json.dumps(result), encoding="utf-8",
        )
        return 0
    except Exception as e:  # noqa: BLE001
        log.exception("remote build failed")
        out = {"status": "failed", "error": repr(e)}
        Path("/tmp/runpod_output.json").write_text(
            json.dumps(out), encoding="utf-8",
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
