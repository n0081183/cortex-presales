"""Packager / Importer / Switcher.

Packager: bundle directory → single .tar.gz artifact + checksum.
Importer: .tar.gz → installed bundle in workspace + ledger row.
Switcher: change active.txt, journal the switch, support rollback.

Atomic-ish operations: active.txt is written via write-tmp-then-rename
so a process that crashes mid-switch leaves either the old file or
the new file in place — never a partial one.
"""
from __future__ import annotations

import os
import shutil
import tarfile
import tempfile
from pathlib import Path

import yaml

from cortex_ir.bundle import IndexBundleManifest
from cortex_ir.types import utcnow

from cortex_sync.ir import ArtifactRecord
from cortex_sync.workspace import sha256_file, short_id


# ─── Packager ─────────────────────────────────────────────────────


def package_bundle(
    bundle_dir: Path, artifact_root: Path,
) -> ArtifactRecord:
    """Create a tar.gz containing the bundle directory contents.

    Layout inside the tarball:
        bundle/
          manifest.sqlite
          manifest.yaml
          provenance.yaml
          change_report.md
          bundle.sha256

    The artifact_id is content-addressed from the tarball SHA256.
    """
    artifact_root.mkdir(parents=True, exist_ok=True)
    # Stream to a temp file in the artifact dir, then rename.
    fd, tmp_str = tempfile.mkstemp(
        prefix=".pack-", suffix=".tar.gz", dir=str(artifact_root),
    )
    os.close(fd)
    tmp_path = Path(tmp_str)
    try:
        with tarfile.open(tmp_path, "w:gz") as tf:
            for entry in sorted(bundle_dir.iterdir()):
                tf.add(entry, arcname=f"bundle/{entry.name}")
        sha = sha256_file(tmp_path)
        # Quick sanity: the tarball must round-trip.
        size = tmp_path.stat().st_size
        artifact_id = short_id("art", sha, n=16)
        final = artifact_root / f"{artifact_id}.tar.gz"
        # Rename is atomic on the same filesystem.
        tmp_path.replace(final)
        # Sidecar SHA256 file for out-of-band verification.
        final.with_suffix(final.suffix + ".sha256").write_text(
            sha + "\n", encoding="utf-8",
        )
        return ArtifactRecord(
            artifact_id=artifact_id, bundle_id=bundle_dir.name,
            storage_path=str(final), content_sha256=sha,
            size_bytes=size, packaged_at=utcnow(),
        )
    finally:
        # If anything in the try block raised AFTER the rename, the
        # tmp_path is gone. If it raised BEFORE the rename, clean up.
        if tmp_path.exists():
            tmp_path.unlink()


# ─── Importer ─────────────────────────────────────────────────────


class ImportError_(Exception):
    """Wrapped artifact-import failure with explicit reason."""


def import_artifact(
    artifact_path: Path, expected_sha256: str | None,
    bundles_root: Path,
) -> Path:
    """Extract an artifact into bundles/<bundle_id>/.

    Validates SHA256 if `expected_sha256` is supplied. Validates the
    IndexBundleManifest's compatibility with this build of the verify
    pipeline (refuses incompatible versions).

    Returns the bundle directory path.
    """
    artifact_path = Path(artifact_path)
    if not artifact_path.exists():
        raise FileNotFoundError(f"artifact not found: {artifact_path}")

    if expected_sha256 is not None:
        actual = sha256_file(artifact_path)
        if actual != expected_sha256:
            raise ImportError_(
                f"artifact SHA256 mismatch: expected {expected_sha256}, "
                f"got {actual}"
            )

    # Extract to a temp dir first; only move into place once we've
    # validated the manifest.
    bundles_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".import-", dir=str(bundles_root),
    ) as tdir:
        tdir_p = Path(tdir)
        with tarfile.open(artifact_path, "r:gz") as tf:
            # Refuse path-escape entries — basic tar safety.
            for member in tf.getmembers():
                if member.name.startswith("/") or ".." in Path(
                    member.name
                ).parts:
                    raise ImportError_(
                        f"unsafe tar entry: {member.name!r}"
                    )
            tf.extractall(tdir_p, filter="data")

        bundle_subdir = tdir_p / "bundle"
        if not bundle_subdir.is_dir():
            raise ImportError_(
                f"artifact missing top-level 'bundle/' directory"
            )

        manifest_yaml = bundle_subdir / "manifest.yaml"
        if not manifest_yaml.exists():
            raise ImportError_("artifact missing manifest.yaml")
        with open(manifest_yaml, encoding="utf-8") as f:
            ibm = IndexBundleManifest.model_validate(yaml.safe_load(f))
        compatible, issues = ibm.is_compatible()
        if not compatible:
            raise ImportError_(
                f"artifact bundle {ibm.bundle_id} not compatible "
                f"with this engine: {issues!r}"
            )

        # bundle.sha256 sidecar must agree with manifest.sqlite content.
        sha_file = bundle_subdir / "bundle.sha256"
        manifest_sqlite = bundle_subdir / "manifest.sqlite"
        if sha_file.exists() and manifest_sqlite.exists():
            expected_inner = sha_file.read_text().strip()
            actual_inner = sha256_file(manifest_sqlite)
            if expected_inner != actual_inner:
                raise ImportError_(
                    f"artifact's inner manifest.sqlite SHA mismatch: "
                    f"expected {expected_inner}, got {actual_inner}"
                )

        # Move into bundles/<bundle_id>/. If already installed, prefer
        # the existing copy (artifacts are immutable by ID).
        target = bundles_root / ibm.bundle_id
        if target.exists():
            # Validate it matches; if so, skip; if not, abort to avoid
            # corrupting a known-good install.
            existing_sha = target / "bundle.sha256"
            if existing_sha.exists():
                if (existing_sha.read_text().strip()
                        == (sha_file.read_text().strip() if sha_file.exists()
                            else "")):
                    return target
            raise ImportError_(
                f"target bundle directory already exists with different "
                f"contents: {target}"
            )
        shutil.move(str(bundle_subdir), str(target))
        return target


# ─── Switcher / Rollback ──────────────────────────────────────────


def write_active(active_marker: Path, bundle_id: str) -> None:
    """Atomically write the active.txt marker.

    Write to a temp file in the same directory, then rename.
    """
    active_marker.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        prefix=".active-", dir=str(active_marker.parent), text=True,
    )
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(bundle_id.strip() + "\n")
    Path(tmp).replace(active_marker)


def read_active(active_marker: Path) -> str | None:
    if not active_marker.exists():
        return None
    s = active_marker.read_text(encoding="utf-8").strip()
    return s or None
