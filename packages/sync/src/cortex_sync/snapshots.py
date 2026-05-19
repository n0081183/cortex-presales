"""Raw snapshot writer.

Given a list of FetchedDocument and a target snapshot directory,
write each document to raw/<filename>, write the snapshot.yaml index,
and return a RawSnapshot record.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from cortex_ir.types import utcnow

from cortex_sync.fetchers import FetchedDocument
from cortex_sync.ir import RawDocumentRecord, RawSnapshot
from cortex_sync.workspace import rolling_sha256, sha256_bytes, short_id


def write_raw_snapshot(
    source_id: str, docs: list[FetchedDocument],
    snapshot_dir: Path, sync_log_path: Path | None = None,
) -> RawSnapshot:
    """Persist `docs` under `snapshot_dir` and produce a RawSnapshot.

    Layout:
        snapshot_dir/
            raw/<suggested_filename>
            snapshot.yaml

    The snapshot_id is content-addressed: SHA256 of the rolling hash
    of all document content hashes. Re-fetching the same content
    produces the same snapshot_id.
    """
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = snapshot_dir / "raw"
    raw_dir.mkdir(exist_ok=True)

    per_doc_records: list[RawDocumentRecord] = []
    doc_hashes: list[str] = []
    fetched_at = utcnow()

    # Detect duplicate suggested_filenames defensively.
    seen_filenames: dict[str, str] = {}
    for doc in docs:
        if doc.suggested_filename in seen_filenames:
            raise ValueError(
                f"duplicate suggested_filename "
                f"{doc.suggested_filename!r} "
                f"(publications {seen_filenames[doc.suggested_filename]!r} "
                f"and {doc.publication_id!r})"
            )
        seen_filenames[doc.suggested_filename] = doc.publication_id

        out_path = raw_dir / doc.suggested_filename
        out_path.write_bytes(doc.content)
        sha = sha256_bytes(doc.content)
        doc_hashes.append(sha)
        per_doc_records.append(RawDocumentRecord(
            publication_id=doc.publication_id,
            product_id=doc.product_id,
            source_url=doc.source_url,
            title=doc.title,
            raw_content_path=f"raw/{doc.suggested_filename}",
            content_sha256=sha,
            fetched_at=fetched_at,
        ))

    snapshot_hash = rolling_sha256(doc_hashes)
    snapshot_id = short_id("raw", f"{source_id}:{snapshot_hash}", n=16)

    snapshot = RawSnapshot(
        snapshot_id=snapshot_id, source_id=source_id,
        fetched_at=fetched_at, documents=per_doc_records,
        content_sha256=snapshot_hash,
        storage_path=str(snapshot_dir),
        sync_log_path=str(sync_log_path) if sync_log_path else None,
    )

    # Sidecar metadata.
    (snapshot_dir / "snapshot.yaml").write_text(
        yaml.safe_dump(snapshot.model_dump(mode="json"),
                       sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return snapshot


def read_raw_snapshot(snapshot_dir: Path) -> RawSnapshot:
    """Load a previously-written raw snapshot from disk."""
    meta_path = snapshot_dir / "snapshot.yaml"
    if not meta_path.exists():
        raise FileNotFoundError(f"snapshot.yaml not found in {snapshot_dir}")
    with open(meta_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return RawSnapshot.model_validate(raw)
