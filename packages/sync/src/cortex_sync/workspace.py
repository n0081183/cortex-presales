"""Workspace layout for the SYNC pipeline.

    sync_workspace/
    ├── sync.db                          ← SyncLedger
    ├── sources/<source_id>/snapshots/<snapshot_id>/{raw/, snapshot.yaml, sync.log}
    ├── parsed/<parsed_id>/{chunks.jsonl, parsed.yaml, parse.log}
    ├── bundles/<bundle_id>/{manifest.sqlite, manifest.yaml, change_report.md, provenance.yaml}
    ├── artifacts/<artifact_id>.tar.gz
    └── active.txt                       ← current bundle_id

The layout is content-addressed: each ID embeds a SHA prefix so the
same content under the same source / parser / builder produces the same
path. Re-running a step finds the existing output by ID and either
skips or rewrites in place.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Workspace:
    """Resolved directory layout for one workspace root."""
    root: Path

    @classmethod
    def at(cls, root: Path | str) -> "Workspace":
        root = Path(root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        for sub in ("sources", "parsed", "bundles", "artifacts"):
            (root / sub).mkdir(exist_ok=True)
        return cls(root=root)

    @property
    def ledger_path(self) -> Path:
        return self.root / "sync.db"

    @property
    def active_marker(self) -> Path:
        return self.root / "active.txt"

    @property
    def bundles_root(self) -> Path:
        return self.root / "bundles"

    @property
    def artifacts_root(self) -> Path:
        return self.root / "artifacts"

    def source_dir(self, source_id: str) -> Path:
        d = self.root / "sources" / source_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def snapshot_dir(self, source_id: str, snapshot_id: str) -> Path:
        d = self.source_dir(source_id) / "snapshots" / snapshot_id
        d.mkdir(parents=True, exist_ok=True)
        (d / "raw").mkdir(exist_ok=True)
        return d

    def parsed_dir(self, parsed_id: str) -> Path:
        d = self.root / "parsed" / parsed_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def bundle_dir(self, bundle_id: str) -> Path:
        d = self.root / "bundles" / bundle_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def artifact_path(self, artifact_id: str) -> Path:
        return self.root / "artifacts" / f"{artifact_id}.tar.gz"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def rolling_sha256(items: list[str]) -> str:
    """Concatenated hash for an ordered list. Used to fingerprint a
    snapshot from its per-document hashes."""
    h = hashlib.sha256()
    for item in items:
        h.update(item.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def short_id(prefix: str, content: str, n: int = 16) -> str:
    """Content-addressed ID. `n` is hex chars (n//2 bytes)."""
    return f"{prefix}_{hashlib.sha256(content.encode()).hexdigest()[:n]}"
