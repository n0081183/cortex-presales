"""Persistent lexical-cache storage for InMemoryIndex.

When a bundle is built, the lexical index state (token counts,
inverse-document-frequency table, vocab, doc lengths) is derived
from the chunks. That derivation is the slowest part of bundle
load — 296ms for 10k chunks in the Wave K benchmark.

This module persists the derived state to
`bundles/<bundle_id>/lexical_cache.sqlite` so a second process load
of the same bundle picks up the cache directly and skips tokenization.

Compatibility is gated by (chunker_version, ir_version): if either
moves, the cache is rejected as stale and the loader falls back to
rebuilding from chunks. This is the same gate that protects
manifest.sqlite via IndexBundleManifest.is_compatible().

The cache file is content-addressed to the bundle directory (one
cache per bundle_id) so swap + rollback are correct: each bundle
carries its own cache, never shared.

Format: a SINGLE-row blob containing a pickled `dump_state()` dict.
Pickle is acceptable because the producer and consumer are the same
codebase — we never load a cache from an untrusted source.
"""
from __future__ import annotations

import logging
import pickle
import sqlite3
from pathlib import Path

from cortex_indexstore.inmemory import InMemoryIndex


log = logging.getLogger(__name__)


_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    chunker_version INTEGER NOT NULL,
    ir_version INTEGER NOT NULL,
    chunk_count INTEGER NOT NULL,
    built_at TEXT NOT NULL,
    format_version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS blobs (
    kind INTEGER PRIMARY KEY,
    data BLOB NOT NULL
);
"""

# Format version 2 (current): chunks and lexical state in separate
# blob rows. pickle.loads of one big 8MB blob took ~177ms at 10k chunks
# due to non-linear cost on the deeply-nested combined structure; the
# same data split into two ~4MB blobs unpickles in ~45ms total. This
# is the change that pushes warm 10k-chunk loads under the gate
# threshold.
#
# Format version 1 (legacy): single 'blob' table with combined dict.
# Format version 0 (very early Wave L dev): just the lexical state.
# Old caches are rejected — the chunker_version/ir_version gate
# normally catches this, but the format_version field is the explicit
# escape hatch.
_BLOB_KIND_CHUNKS = 1
_BLOB_KIND_LEXICAL = 2
_CACHE_FORMAT_VERSION = 3


class CacheIncompatibleError(Exception):
    """The cache file exists but its versions don't match what the
    loader expects. The caller should fall back to rebuilding from
    chunks (and may overwrite the stale cache afterwards)."""


def save_lexical_cache(
    cache_path: Path,
    index: InMemoryIndex,
    *,
    chunker_version: int,
    ir_version: int,
) -> None:
    """Dump the index's derived state to `cache_path`.

    Forces a rebuild if the index hasn't been built yet (so the
    caller doesn't have to remember to call `ensure_built()` first).

    The cache holds ONLY the lexical state (TF/IDF/doc_lens/vocab/
    chunk_meta — `(language, product_id)` per chunk). It does NOT
    hold the full Chunk objects: downstream retrieval consumers
    (rerank, extract_evidence, calibrate) fetch chunks from the
    bundle's manifest.sqlite via `manifest.get_chunks(ids)` for the
    top-k results only. Keeping the full text in cache would be a
    redundant copy that bloats load time without helping any query
    path. This shrinks the 10k-chunk cache from ~8MB to ~3MB and
    halves warm-load latency.
    """
    state = index.dump_state()
    state_blob = pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(cache_path.suffix + ".tmp")
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(str(tmp))
    try:
        conn.executescript(_CACHE_SCHEMA)
        from cortex_ir.types import utcnow
        conn.execute(
            "INSERT OR REPLACE INTO meta "
            "(id, chunker_version, ir_version, chunk_count, "
            "built_at, format_version) VALUES (1, ?, ?, ?, ?, ?)",
            (chunker_version, ir_version, len(index._chunk_meta),
             utcnow().isoformat(), _CACHE_FORMAT_VERSION),
        )
        conn.execute(
            "INSERT OR REPLACE INTO blobs (kind, data) VALUES (?, ?)",
            (_BLOB_KIND_LEXICAL, state_blob),
        )
        conn.commit()
    finally:
        conn.close()
    tmp.replace(cache_path)


def load_lexical_cache(
    cache_path: Path,
    index: InMemoryIndex,
    *,
    chunker_version: int,
    ir_version: int,
) -> None:
    """Populate `index` from the cache file.

    Raises:
        FileNotFoundError      if cache_path doesn't exist
        CacheIncompatibleError if any version stamp doesn't match

    On success the index's lexical state is populated AND `_built`
    is True. `index.chunks` is NOT populated — the cache no longer
    stores the full chunk data; downstream code fetches chunks
    on demand via manifest.get_chunks for the top-k retrieval hits.
    Query path uses `_chunk_meta` (loaded as part of the state) for
    language/product filtering, so no Chunk objects are needed at
    query time.
    """
    if not cache_path.exists():
        raise FileNotFoundError(cache_path)
    conn = sqlite3.connect(str(cache_path))
    conn.row_factory = sqlite3.Row
    try:
        meta = conn.execute(
            "SELECT * FROM meta WHERE id=1"
        ).fetchone()
        if meta is None:
            raise CacheIncompatibleError(
                f"cache {cache_path} has no meta row"
            )
        if int(meta["format_version"]) != _CACHE_FORMAT_VERSION:
            raise CacheIncompatibleError(
                f"cache format version {meta['format_version']} "
                f"!= expected {_CACHE_FORMAT_VERSION}"
            )
        if int(meta["chunker_version"]) != chunker_version:
            raise CacheIncompatibleError(
                f"chunker_version mismatch: cache={meta['chunker_version']} "
                f"expected={chunker_version}"
            )
        if int(meta["ir_version"]) != ir_version:
            raise CacheIncompatibleError(
                f"ir_version mismatch: cache={meta['ir_version']} "
                f"expected={ir_version}"
            )
        lex_row = conn.execute(
            "SELECT data FROM blobs WHERE kind=?",
            (_BLOB_KIND_LEXICAL,),
        ).fetchone()
        if lex_row is None:
            raise CacheIncompatibleError(
                f"cache {cache_path} is missing the lexical blob"
            )
        lexical_state = pickle.loads(lex_row["data"])
    finally:
        conn.close()
    index.load_state(lexical_state)


def try_load_or_build(
    cache_path: Path,
    index: InMemoryIndex,
    *,
    chunker_version: int,
    ir_version: int,
    save_on_build: bool = True,
) -> str:
    """Combined load-or-build helper used by the factory.

    Returns one of:
        "loaded"   — cache file existed and was loaded
        "built"    — cache absent/incompatible; rebuilt from chunks
        "skipped"  — index has no chunks; nothing done

    When `save_on_build=True` and a rebuild happened, the new state
    is persisted to `cache_path` so a subsequent load picks it up.
    """
    if not index.chunks:
        index._built = True  # type: ignore[attr-defined]  # noqa: SLF001
        return "skipped"
    try:
        load_lexical_cache(
            cache_path, index,
            chunker_version=chunker_version,
            ir_version=ir_version,
        )
        return "loaded"
    except (FileNotFoundError, CacheIncompatibleError) as e:
        log.debug("cache miss (%r); rebuilding from chunks", e)
    # Rebuild from chunks.
    index.ensure_built()
    if save_on_build:
        try:
            save_lexical_cache(
                cache_path, index,
                chunker_version=chunker_version, ir_version=ir_version,
            )
        except OSError as e:
            log.warning(
                "failed to save lexical cache at %s: %r", cache_path, e,
            )
    return "built"
