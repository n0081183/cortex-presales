"""Raw → parsed snapshot.

Walks a RawSnapshot and produces chunks. For HTML, strips tags
crudely (we're not running a full DOM parser — same engine the
existing intake uses). For plain text, splits on paragraph boundaries.
For each document the parser emits a sequence of Chunks consumable by
the indexer.

The parsed snapshot's content is written as chunks.jsonl: one Chunk
JSON per line, in stable order, plus a parsed.yaml metadata sidecar.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from cortex_ir.chunk import Chunk
from cortex_ir.types import utcnow

from cortex_sync.ir import ParsedChunkPreview, ParsedSnapshot, ParserVersion
from cortex_sync.snapshots import read_raw_snapshot
from cortex_sync.workspace import rolling_sha256, sha256_bytes, short_id


_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_PARAGRAPH_BREAK_RE = re.compile(r"\n\s*\n")


def _strip_html(s: str) -> str:
    """Quick HTML strip. Good enough for documentation pages whose
    structure is paragraphs. Full DOM parsing happens in the intake
    pipeline (Wave D); this is the lighter cleanup at sync time."""
    s = _HTML_TAG_RE.sub(" ", s)
    return _WHITESPACE_RE.sub(" ", s).strip()


def _paragraphs(text: str) -> list[str]:
    parts = _PARAGRAPH_BREAK_RE.split(text)
    return [p.strip() for p in parts if p and p.strip()]


def _detect_language(text: str) -> str:
    """Crude lang detect: look for PL diacritics. Default en."""
    pl_chars = "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ"
    if any(c in text for c in pl_chars):
        return "pl"
    return "en"


def parse_raw_snapshot(
    snapshot_dir: Path, parsed_dir: Path,
) -> tuple[ParsedSnapshot, list[Chunk]]:
    """Parse all documents in a raw snapshot into a chunk list.

    Writes:
        parsed_dir/chunks.jsonl       — one Chunk JSON per line
        parsed_dir/parsed.yaml        — metadata sidecar
        parsed_dir/parse.log          — per-document line trace

    Returns the ParsedSnapshot record and the chunks (for in-memory
    handoff to the builder when running synchronously).
    """
    snap = read_raw_snapshot(snapshot_dir)
    parsed_dir.mkdir(parents=True, exist_ok=True)
    log_path = parsed_dir / "parse.log"
    chunks_path = parsed_dir / "chunks.jsonl"

    chunks: list[Chunk] = []
    parsed_at = utcnow()
    with open(log_path, "w", encoding="utf-8") as logf, \
         open(chunks_path, "w", encoding="utf-8") as cf:
        logf.write(f"[parser v{ParserVersion}] snapshot={snap.snapshot_id}\n")
        for doc in snap.documents:
            raw_path = snapshot_dir / doc.raw_content_path
            raw_bytes = raw_path.read_bytes()
            text = raw_bytes.decode("utf-8", errors="replace")
            # If it looks like HTML, strip; otherwise keep as-is.
            if "<" in text[:200] and ">" in text[:200]:
                text = _strip_html(text)
            paragraphs = _paragraphs(text)
            language = _detect_language(text)

            doc_chunks: list[Chunk] = []
            cursor = 0
            for i, para in enumerate(paragraphs):
                ch_start = cursor
                ch_end = cursor + len(para)
                cursor = ch_end + 2  # paragraph break
                if not para:
                    continue
                ch = Chunk(
                    chunk_id=Chunk.compute_id(
                        publication_id=doc.publication_id,
                        topic_id=f"p{i}",
                        char_offset_start=ch_start, char_offset_end=ch_end,
                        text=para,
                    ),
                    publication_id=doc.publication_id,
                    topic_id=f"p{i}",
                    product_id=doc.product_id,
                    source_url=doc.source_url,
                    language=language,  # type: ignore[arg-type]
                    text=para,
                    char_offset_start=ch_start, char_offset_end=ch_end,
                    content_sha256=Chunk.compute_content_sha(para),
                    created_at=parsed_at,
                    breadcrumb=[doc.title],
                )
                doc_chunks.append(ch)
                cf.write(ch.model_dump_json() + "\n")
            chunks.extend(doc_chunks)
            logf.write(f"  {doc.publication_id}: {len(doc_chunks)} chunks "
                       f"(lang={language})\n")

        logf.write(f"[parser v{ParserVersion}] done: {len(chunks)} chunks "
                   f"across {len(snap.documents)} documents\n")

    # Content-addressed parsed_id from rolling chunk hashes.
    chunk_hashes = [c.content_sha256 for c in chunks]
    parsed_hash = rolling_sha256(chunk_hashes)
    parsed_id = short_id(
        "parsed",
        f"{snap.snapshot_id}:{ParserVersion}:{parsed_hash}", n=16,
    )

    snapshot = ParsedSnapshot(
        parsed_id=parsed_id,
        raw_snapshot_id=snap.snapshot_id,
        parser_version=ParserVersion,
        parsed_at=parsed_at,
        chunk_count=len(chunks),
        document_count=len(snap.documents),
        content_sha256=parsed_hash,
        storage_path=str(parsed_dir),
    )
    (parsed_dir / "parsed.yaml").write_text(
        yaml.safe_dump(snapshot.model_dump(mode="json"),
                       sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return snapshot, chunks


def read_parsed_snapshot(
    parsed_dir: Path,
) -> tuple[ParsedSnapshot, list[Chunk]]:
    """Reload a previously-parsed snapshot from disk."""
    with open(parsed_dir / "parsed.yaml", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    snapshot = ParsedSnapshot.model_validate(raw)
    chunks: list[Chunk] = []
    with open(parsed_dir / "chunks.jsonl", encoding="utf-8") as f:
        for line in f:
            chunks.append(Chunk.model_validate_json(line))
    return snapshot, chunks
