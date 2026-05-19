"""Diff between two parsed snapshots.

Compares chunks by publication_id with TWO independent layers:

  byte diff:     content_sha256 set difference per publication.
                 Catches every change down to a single character of
                 whitespace.

  semantic diff: hash of the normalized text (whitespace collapsed,
                 HTML stripped, lowercased). Cosmetic-only changes
                 (re-flowed whitespace, added/removed HTML tags around
                 the same words) report byte=changed but semantic=unchanged.

The change report shows both columns so operators can decide whether
a "modification" actually warrants action.

Emits a structured DiffSummary plus a Markdown report.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from pathlib import Path

from cortex_ir.chunk import Chunk
from cortex_ir.types import utcnow

from cortex_sync.ir import DiffSummary
from cortex_sync.parser import read_parsed_snapshot
from cortex_sync.workspace import short_id


# Normalization: collapse all whitespace, strip HTML, lowercase.
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    """Return the text in a form whose hash is stable across cosmetic
    whitespace + HTML differences."""
    return _WS_RE.sub(" ", _HTML_TAG_RE.sub(" ", text)).strip().lower()


def _semantic_sha(text: str) -> str:
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()


def _by_publication(chunks: list[Chunk]) -> dict[str, list[Chunk]]:
    out: dict[str, list[Chunk]] = defaultdict(list)
    for c in chunks:
        out[c.publication_id].append(c)
    return out


def compute_diff(
    new_parsed_dir: Path,
    old_parsed_dir: Path | None,
    report_path: Path,
) -> DiffSummary:
    """Compute the diff and write the change report.

    If `old_parsed_dir` is None, this is the FIRST build and every
    publication counts as an addition. For modifications, both the
    byte-diff and the semantic-diff are surfaced.
    """
    new_snap, new_chunks = read_parsed_snapshot(new_parsed_dir)
    new_by_pub = _by_publication(new_chunks)

    if old_parsed_dir is None:
        old_snap, old_chunks = None, []
        old_by_pub: dict[str, list[Chunk]] = {}
    else:
        old_snap, old_chunks = read_parsed_snapshot(old_parsed_dir)
        old_by_pub = _by_publication(old_chunks)

    additions: list[str] = []
    removals: list[str] = []
    # (pub_id, byte_changed_count, semantic_changed_bool)
    modifications: list[tuple[str, int, bool]] = []

    for pub_id, chunks in new_by_pub.items():
        if pub_id not in old_by_pub:
            additions.append(pub_id)
            continue
        # Byte diff: symmetric difference on content_sha256.
        new_byte_hashes = {c.content_sha256 for c in chunks}
        old_byte_hashes = {c.content_sha256 for c in old_by_pub[pub_id]}
        byte_symmetric = new_byte_hashes ^ old_byte_hashes
        # Semantic diff: same shape on normalized hashes.
        new_sem_hashes = {_semantic_sha(c.text) for c in chunks}
        old_sem_hashes = {
            _semantic_sha(c.text) for c in old_by_pub[pub_id]
        }
        semantic_changed = bool(new_sem_hashes ^ old_sem_hashes)
        if byte_symmetric:
            modifications.append(
                (pub_id, len(byte_symmetric), semantic_changed),
            )

    for pub_id in old_by_pub:
        if pub_id not in new_by_pub:
            removals.append(pub_id)

    additions.sort()
    removals.sort()
    modifications.sort()

    # Write Markdown report
    report_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = ["# Change report\n"]
    lines.append(f"- **New parsed snapshot**: `{new_snap.parsed_id}` "
                 f"({new_snap.chunk_count} chunks, "
                 f"{new_snap.document_count} documents)")
    if old_snap is not None:
        lines.append(f"- **Old parsed snapshot**: `{old_snap.parsed_id}` "
                     f"({old_snap.chunk_count} chunks, "
                     f"{old_snap.document_count} documents)")
    else:
        lines.append("- **Old parsed snapshot**: (none — first build)")
    lines.append("")
    # Aggregate counts. A modification counts as "semantically changed"
    # only if its normalized hashes differ; the rest are cosmetic.
    semantic_changes = sum(1 for _, _, sc in modifications if sc)
    cosmetic_changes = len(modifications) - semantic_changes
    lines.append("## Summary")
    lines.append(f"- Additions: **{len(additions)}**")
    lines.append(f"- Removals: **{len(removals)}**")
    lines.append(f"- Modifications: **{len(modifications)}** "
                 f"({semantic_changes} semantic, {cosmetic_changes} cosmetic-only)")
    lines.append("")
    if additions:
        lines.append("## Added publications")
        for p in additions:
            lines.append(f"- `{p}`")
        lines.append("")
    if removals:
        lines.append("## Removed publications")
        for p in removals:
            lines.append(f"- `{p}`")
        lines.append("")
    if modifications:
        lines.append("## Modified publications")
        lines.append("")
        lines.append("| Publication | Bytes changed | Semantic |")
        lines.append("| --- | --- | --- |")
        for pub_id, n, sem in modifications:
            sem_label = "changed" if sem else "unchanged (cosmetic only)"
            lines.append(f"| `{pub_id}` | {n} chunk(s) | {sem_label} |")
        lines.append("")
    if not (additions or removals or modifications):
        lines.append("_No changes detected._")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    diff_id = short_id(
        "diff",
        f"{new_snap.parsed_id}:{old_snap.parsed_id if old_snap else 'NONE'}",
        n=16,
    )
    return DiffSummary(
        diff_id=diff_id,
        new_parsed_id=new_snap.parsed_id,
        old_parsed_id=old_snap.parsed_id if old_snap else None,
        additions=len(additions),
        removals=len(removals),
        modifications=len(modifications),
        report_path=str(report_path),
        computed_at=utcnow(),
    )
