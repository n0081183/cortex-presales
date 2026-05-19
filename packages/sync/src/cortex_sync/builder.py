"""Builder: parsed snapshot + chunks → on-disk bundle.

A bundle is a self-contained directory:
    bundles/<bundle_id>/
        manifest.sqlite      — the ManifestStore the verify engine reads
        manifest.yaml        — the IndexBundleManifest (Pydantic-validated)
        provenance.yaml      — BundleProvenance
        change_report.md     — copied from the diff stage
        bundle.sha256        — single-line SHA256 over manifest.sqlite

The bundle_id is content-addressed from (parsed_id + embedder + IR
versions) so the same inputs always produce the same ID.

This is the LOCAL builder. The RunPod builder (in runpod.py) wraps
this same logic but executes it on remote hardware. Either way the
output is a directory the importer can install.
"""
from __future__ import annotations

import platform
import shutil
import socket
from pathlib import Path

import yaml

from cortex_corpus.manifest import ManifestStore
from cortex_ir.bundle import IndexBundleManifest
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow
from cortex_ir.version import (
    ALIASES_VERSION, CHUNKER_VERSION, IR_VERSION,
    ONTOLOGY_VERSION, RULES_VERSION,
)

from cortex_sync.ir import BundleProvenance, ParsedSnapshot
from cortex_sync.workspace import sha256_file, short_id

# Stand-in embedder identifier for the no-GPU build path. The actual
# bundle the verify engine uses with InMemoryIndex doesn't need real
# embeddings; this string just records WHAT we built with so a future
# real-GPU bundle can be distinguished from a no-op CPU bundle.
LOCAL_BUILDER_EMBEDDING_MODEL_ID = "tfidf-stand-in"
LOCAL_BUILDER_EMBEDDING_SHA = (
    "0" * 64  # sentinel: a real embedder would have a real model SHA
)


def build_bundle_local(
    parsed_id: str, parsed_dir: Path, chunks: list[Chunk],
    bundles_root: Path,
    manifest_schema_path: Path,
    *,
    builder_run_id: str,
    diff_id: str | None,
    diff_report_path: Path | None,
    previous_bundle_id: str | None,
    source_ids: list[str],
    builder_started_at,
) -> tuple[str, Path]:
    """Build a bundle locally.

    Returns (bundle_id, bundle_dir).

    Idempotent: if the bundle directory already exists with a valid
    bundle.sha256, we don't rebuild; we return the existing id+dir.
    """
    # Content-addressed bundle_id from (parsed + embedder + IR versions)
    fingerprint = (
        f"{parsed_id}|{LOCAL_BUILDER_EMBEDDING_MODEL_ID}|"
        f"{IR_VERSION}|{CHUNKER_VERSION}|{ONTOLOGY_VERSION}|"
        f"{ALIASES_VERSION}|{RULES_VERSION}"
    )
    bundle_id = short_id("bundle", fingerprint, n=16)
    bundle_dir = bundles_root / bundle_id
    sha_file = bundle_dir / "bundle.sha256"

    if sha_file.exists() and (bundle_dir / "manifest.sqlite").exists():
        # Already built; nothing to do.
        return bundle_id, bundle_dir

    bundle_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = bundle_dir / "manifest.sqlite"
    # Defensive: remove a partial file from an aborted previous run.
    if manifest_path.exists():
        manifest_path.unlink()

    # Build the manifest.sqlite store and populate it.
    manifest = ManifestStore.open(manifest_path, manifest_schema_path)
    # One DocumentRecord per publication. Multiple chunks can share a
    # publication_id; dedupe before insert.
    seen_pub: dict[str, Chunk] = {}
    for c in chunks:
        seen_pub.setdefault(c.publication_id, c)
    for pub_id, sample in seen_pub.items():
        manifest.upsert_document(DocumentRecord(
            publication_id=pub_id, product_id=sample.product_id,
            title=sample.breadcrumb[0] if sample.breadcrumb else pub_id,
            source_url=sample.source_url,
            local_path=f"sync/{parsed_id}/{pub_id}",
            state="indexed",
            last_synced_at=utcnow(),
            last_parsed_at=utcnow(),
            last_indexed_at=utcnow(),
        ))
    manifest.upsert_chunks(chunks)

    # Compose the IndexBundleManifest and persist it.
    document_count = len(seen_pub)
    chunk_count = len(chunks)
    completed_at = utcnow()
    ibm = IndexBundleManifest(
        bundle_id=bundle_id,
        embedding_model_id=LOCAL_BUILDER_EMBEDDING_MODEL_ID,
        embedding_model_sha=LOCAL_BUILDER_EMBEDDING_SHA,
        chunker_version=CHUNKER_VERSION,
        ir_version=IR_VERSION,
        rules_version=RULES_VERSION,
        ontology_version=ONTOLOGY_VERSION,
        aliases_version=ALIASES_VERSION,
        chunk_count=chunk_count,
        document_count=document_count,
        built_at=completed_at,
    )
    manifest.insert_bundle(ibm)
    # Compatibility check at write time — fail fast if we just emitted
    # something the local install couldn't accept.
    compatible, issues = ibm.is_compatible()
    if not compatible:
        raise RuntimeError(
            f"freshly-built bundle is not self-compatible: {issues!r}"
        )

    # SHA256 the manifest.sqlite after all writes are complete.
    bundle_sha = sha256_file(manifest_path)
    sha_file.write_text(bundle_sha + "\n", encoding="utf-8")

    # Sidecar metadata.
    (bundle_dir / "manifest.yaml").write_text(
        yaml.safe_dump(ibm.model_dump(mode="json"),
                       sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    provenance = BundleProvenance(
        bundle_id=bundle_id,
        source_ids=source_ids,
        parsed_id=parsed_id,
        diff_id=diff_id,
        builder_kind="local",
        builder_run_id=builder_run_id,
        builder_hostname=socket.gethostname(),
        builder_started_at=builder_started_at,
        builder_completed_at=completed_at,
        embedding_model_id=LOCAL_BUILDER_EMBEDDING_MODEL_ID,
        embedding_model_sha=LOCAL_BUILDER_EMBEDDING_SHA,
        ir_version=IR_VERSION,
        ontology_version=ONTOLOGY_VERSION,
        aliases_version=ALIASES_VERSION,
        chunker_version=CHUNKER_VERSION,
        rules_version=RULES_VERSION,
        previous_bundle_id=previous_bundle_id,
    )
    (bundle_dir / "provenance.yaml").write_text(
        yaml.safe_dump(provenance.model_dump(mode="json"),
                       sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    if diff_report_path is not None and diff_report_path.exists():
        shutil.copy2(diff_report_path, bundle_dir / "change_report.md")

    return bundle_id, bundle_dir
