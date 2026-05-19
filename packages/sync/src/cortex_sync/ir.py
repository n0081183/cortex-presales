"""SYNC mode IR.

Source → RawSnapshot → ParsedSnapshot → Diff → Bundle → Artifact
                          ↓                       ↓
                     change_report.md         active_index

All types are Pydantic with extra='forbid'. Storage paths are
Path-typed but serialized as strings.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cortex_ir.types import Sha256Hex, UtcDatetime


FetcherKind = Literal["mock", "cortex_docs_sync_v3", "http_get"]
BuilderKind = Literal["local", "runpod"]
ActiveReason = Literal["install", "switch", "rollback"]
ParserVersion = 1


class SourceDefinition(BaseModel):
    """One configured upstream documentation source.

    `cortex_docs_sync_v3` references the external sync tool at
    https://github.com/n0081183/cortex-docs-sync-v3. The actual
    invocation is hidden behind a Fetcher implementation; this enum
    just records WHICH fetcher to use at run time.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$", min_length=2)
    label: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    fetcher_kind: FetcherKind
    enabled: bool = True
    # Free-form fetcher-specific options. Each Fetcher implementation
    # declares what it expects here.
    options: dict[str, object] = Field(default_factory=dict)


class RawDocumentRecord(BaseModel):
    """One document inside a raw snapshot."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    publication_id: str = Field(min_length=1)
    product_id: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    title: str
    raw_content_path: str  # path relative to snapshot's raw/ dir
    content_sha256: Sha256Hex
    fetched_at: UtcDatetime
    fetch_attempt_count: int = Field(default=1, ge=1)


class RawSnapshot(BaseModel):
    """A point-in-time fetch of all documents from one source."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    snapshot_id: str = Field(pattern=r"^raw_[0-9a-f]{16}$")
    source_id: str
    fetched_at: UtcDatetime
    documents: list[RawDocumentRecord]
    content_sha256: Sha256Hex  # rolling hash of all document hashes
    storage_path: str
    sync_log_path: str | None = None


class ParsedChunkPreview(BaseModel):
    """Minimal per-chunk summary stored in the parsed snapshot's index
    file (chunks.jsonl). The full Chunk lands in the index only at
    build time."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_id: Sha256Hex
    publication_id: str
    product_id: str
    char_count: int = Field(ge=1)
    content_sha256: Sha256Hex


class ParsedSnapshot(BaseModel):
    """A parser-version-stamped parse of a raw snapshot."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    parsed_id: str = Field(pattern=r"^parsed_[0-9a-f]{16}$")
    raw_snapshot_id: str
    parser_version: int = Field(ge=1)
    parsed_at: UtcDatetime
    chunk_count: int = Field(ge=0)
    document_count: int = Field(ge=0)
    content_sha256: Sha256Hex
    storage_path: str


class DiffSummary(BaseModel):
    """Counts of additions/removals/modifications between two parsed
    snapshots. The detailed per-publication list lives in
    change_report.md."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    diff_id: str = Field(pattern=r"^diff_[0-9a-f]{16}$")
    new_parsed_id: str
    old_parsed_id: str | None = None  # None for the first build
    additions: int = Field(ge=0)
    removals: int = Field(ge=0)
    modifications: int = Field(ge=0)
    report_path: str
    computed_at: UtcDatetime


class BundleProvenance(BaseModel):
    """Provenance metadata baked into every built bundle.

    Mandatory NN-list item: every artifact knows where it came from,
    what built it, and what versions of every knowledge artifact were
    in effect at build time.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)

    bundle_id: str
    source_ids: list[str]
    parsed_id: str
    diff_id: str | None = None
    builder_kind: BuilderKind
    builder_run_id: str
    builder_hostname: str
    builder_started_at: UtcDatetime
    builder_completed_at: UtcDatetime
    embedding_model_id: str
    embedding_model_sha: Sha256Hex
    ir_version: int
    ontology_version: int
    aliases_version: int
    chunker_version: int
    rules_version: int
    previous_bundle_id: str | None = None


class ArtifactRecord(BaseModel):
    """A packaged .tar.gz artifact, ready to ship to a local install."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    artifact_id: str = Field(pattern=r"^art_[0-9a-f]{16}$")
    bundle_id: str
    storage_path: str
    content_sha256: Sha256Hex
    size_bytes: int = Field(ge=0)
    packaged_at: UtcDatetime


class ActiveSwitchRecord(BaseModel):
    """One entry in the active-bundle history."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int = Field(ge=1)
    bundle_id: str
    switched_at: UtcDatetime
    reason: ActiveReason


class SyncRunRecord(BaseModel):
    """One pipeline-step invocation. Persisted to sync_runs table."""
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(pattern=r"^run_[0-9a-f]{16}$")
    source_id: str | None = None
    action: str
    status: Literal["started", "succeeded", "failed", "skipped"]
    started_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    error_msg: str | None = None
    payload_json: str | None = None  # arbitrary metadata
