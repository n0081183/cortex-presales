"""In-memory retrieval implementations.

A placeholder for the production stack (BGE-m3 + LanceDB + tantivy +
BGE-reranker-v2-m3). Provides BM25 for lexical and TF-IDF cosine as a
dense stand-in. Quality is low compared to learned embeddings; this
keeps the pipeline exercisable end-to-end without GPU/model downloads.

The dense slot is intentionally not "neural-looking"; it's surface-form
similarity. Swap in the real DenseIndex implementation before relying
on this for production verdicts.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable

from cortex_ir.chunk import Chunk
from cortex_ir.types import ChunkId, Locale, ProductId

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text)]


def _cosine(a: dict[int, float], b: dict[int, float]) -> float:
    if not a or not b:
        return 0.0
    common = a.keys() & b.keys()
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


@dataclass
class InMemoryIndex:
    """Combined in-memory index: holds chunks, BM25 stats, TF-IDF vocab.

    Tokenization is **lazy**: `index(chunks)` stores chunks in O(N) but
    does NOT tokenize. The first call to `query_dense` or `query_lexical`
    pays the rebuild cost; subsequent queries hit the cached state.

    Filter metadata vs full chunks. The query path only needs each
    chunk's language and product_id (for filtering). Downstream
    retrieval consumers (rerank, extract_evidence) fetch the full
    Chunk objects from the manifest via `manifest.get_chunks(ids)` —
    they never read from `index.chunks`. So the warm-load cache only
    needs the slim `(language, product_id)` projection, NOT the full
    chunk text. That's the big space + time win at 10k+ chunks.

    For pre-computed caches see lexical_cache.py — `load_state()` and
    `dump_state()` move the derived dicts to/from disk so a second
    process-load of the same bundle skips the rebuild entirely.
    """

    # Full chunks dict — populated on the COLD path (manifest.iter_chunks).
    # Not populated when the cache is loaded; would be wasted bytes.
    chunks: dict[ChunkId, Chunk] = field(default_factory=dict)
    # Slim per-chunk filter metadata: (language, product_id). Always
    # populated. On the cold path we derive it from chunks; on the
    # warm path it's loaded from the cache directly.
    _chunk_meta: dict[ChunkId, tuple[str, str]] = field(default_factory=dict)
    _doc_lens: dict[ChunkId, int] = field(default_factory=dict)
    _avgdl: float = 0.0
    _df: Counter = field(default_factory=Counter)
    _tf: dict[ChunkId, Counter] = field(default_factory=dict)
    _idf: dict[str, float] = field(default_factory=dict)
    _vocab: dict[str, int] = field(default_factory=dict)
    # Set True once _doc_lens / _df / _tf / _idf / _vocab are populated.
    _built: bool = False

    def index(self, chunks: Iterable[Chunk]) -> None:
        """Store chunks. Does NOT tokenize — that happens lazily on the
        first search. Use `ensure_built()` to force the rebuild eagerly
        (e.g. during a benchmark or a warmup call)."""
        for c in chunks:
            self.chunks[c.chunk_id] = c
            self._chunk_meta[c.chunk_id] = (c.language, c.product_id)
        self._built = False

    def ensure_built(self) -> None:
        """Force tokenization now. Idempotent."""
        if not self._built:
            self._rebuild()

    def load_state(self, state: dict) -> None:
        """Populate derived state from a previously-dumped dict.

        State shape is exactly what `dump_state()` returns. After load,
        `_built` is True and queries skip the rebuild path.

        Critical perf note: we assign by reference rather than re-
        wrapping Counter/dict objects. pickle.loads already preserves
        the types (Counter unpickles as Counter, dict as dict), so a
        re-wrap is wasted O(N*M) work. dump_state takes a defensive
        copy when serializing so the producer's state isn't aliased
        through the cache file.
        """
        self._chunk_meta = state["chunk_meta"]
        self._doc_lens = state["doc_lens"]
        self._avgdl = float(state["avgdl"])
        self._df = state["df"]
        self._tf = state["tf"]
        self._idf = state["idf"]
        self._vocab = state["vocab"]
        self._built = True

    def dump_state(self) -> dict:
        """Serialize derived state to a dict suitable for pickling /
        JSON / sqlite blob storage. Caller is responsible for keeping
        the state in sync with the chunks it was derived from."""
        if not self._built:
            self._rebuild()
        return {
            "chunk_meta": dict(self._chunk_meta),
            "doc_lens": dict(self._doc_lens),
            "avgdl": self._avgdl,
            "df": dict(self._df),
            "tf": {cid: dict(counts) for cid, counts in self._tf.items()},
            "idf": dict(self._idf),
            "vocab": dict(self._vocab),
        }

    def memory_estimate_bytes(self) -> dict:
        """Best-effort byte estimate. Aims for ±20% accuracy without
        psutil. Counts:
          * chunks: sum of text length + per-chunk overhead. Returns 0
            when chunks were loaded from the slim cache (no text held
            in process; downstream fetches via manifest on demand).
          * chunk_meta: language + product_id strings per chunk
          * posting lists: sum of token lengths in tf + 16B per entry
          * vocab / idf / df: term len + 16B per entry
        """
        # Constant overheads chosen to match dict + str overhead
        # measured on CPython 3.12 (24B/dict-entry, 49B/empty-str).
        ENTRY = 64
        TEXT_OVERHEAD = 49
        chunks_bytes = 0
        for c in self.chunks.values():
            chunks_bytes += (
                len(c.text) + TEXT_OVERHEAD
                + len(c.chunk_id) + len(c.publication_id)
                + len(c.product_id) + len(c.source_url)
                + ENTRY * 8  # 8 fields per chunk approx
            )
        meta_bytes = 0
        for cid, (lang, pid) in self._chunk_meta.items():
            meta_bytes += len(cid) + len(lang) + len(pid) + ENTRY
        postings_bytes = 0
        if self._built:
            for cid, counts in self._tf.items():
                postings_bytes += len(cid) + ENTRY
                for term, n in counts.items():
                    postings_bytes += len(term) + ENTRY + 8
        vocab_bytes = 0
        if self._built:
            for term in self._vocab:
                vocab_bytes += len(term) + ENTRY
            for term in self._idf:
                vocab_bytes += len(term) + ENTRY + 16  # float
        return {
            "chunks_bytes": chunks_bytes,
            "chunk_meta_bytes": meta_bytes,
            "postings_bytes": postings_bytes,
            "vocab_bytes": vocab_bytes,
            "total_bytes": (
                chunks_bytes + meta_bytes + postings_bytes + vocab_bytes
            ),
            "built": self._built,
            "chunk_count": len(self._chunk_meta),
        }

    def _rebuild(self) -> None:
        n = len(self.chunks)
        if n == 0:
            self._built = True
            return
        # Ensure _chunk_meta is in sync (defensive: index() already
        # populates it, but a direct .chunks assignment in tests would
        # bypass that).
        if len(self._chunk_meta) != n:
            self._chunk_meta = {
                cid: (c.language, c.product_id)
                for cid, c in self.chunks.items()
            }
        toks: dict[ChunkId, list[str]] = {
            cid: _tokenize(c.text) for cid, c in self.chunks.items()
        }
        self._doc_lens = {cid: len(t) for cid, t in toks.items()}
        self._avgdl = sum(self._doc_lens.values()) / max(1, n)
        self._df = Counter()
        self._tf = {}
        for cid, t in toks.items():
            counts = Counter(t)
            self._tf[cid] = counts
            for term in counts:
                self._df[term] += 1
        self._idf = {
            term: math.log(1 + (n - df + 0.5) / (df + 0.5))
            for term, df in self._df.items()
        }
        self._vocab = {term: i for i, term in enumerate(sorted(self._idf))}
        self._built = True

    # ─── dense (TF-IDF cosine stand-in) ─────────────────────────────
    def query_dense(
        self, *, query_text: str, language: Locale,
        product_filter: list[ProductId], top_k: int,
    ) -> list[tuple[ChunkId, float]]:
        if not self._chunk_meta:
            return []
        if not self._built:
            self._rebuild()
        q_vec = self._vec(Counter(_tokenize(query_text)))
        scores: list[tuple[ChunkId, float]] = []
        for cid, (lang, pid) in self._chunk_meta.items():
            if lang != language:
                continue
            if product_filter and pid not in product_filter:
                continue
            d_vec = self._vec(self._tf.get(cid, Counter()))
            s = _cosine(q_vec, d_vec)
            if s > 0:
                scores.append((cid, s))
        scores.sort(key=lambda x: -x[1])
        return scores[:top_k]

    def _vec(self, counts: Counter) -> dict[int, float]:
        total = sum(counts.values()) or 1
        out: dict[int, float] = {}
        for term, c in counts.items():
            if term not in self._vocab:
                continue
            out[self._vocab[term]] = (c / total) * self._idf.get(term, 0.0)
        return out

    # ─── lexical (BM25) ─────────────────────────────────────────────
    def query_lexical(
        self, *, keywords: list[str], language: Locale,
        product_filter: list[ProductId], top_k: int,
        k1: float = 1.5, b: float = 0.75,
    ) -> list[tuple[ChunkId, float]]:
        if not self._chunk_meta:
            return []
        if not self._built:
            self._rebuild()
        terms = [t.lower() for t in keywords if t]
        scores: list[tuple[ChunkId, float]] = []
        for cid, (lang, pid) in self._chunk_meta.items():
            if lang != language:
                continue
            if product_filter and pid not in product_filter:
                continue
            tf = self._tf.get(cid, Counter())
            dl = self._doc_lens.get(cid, 0)
            s = 0.0
            for term in terms:
                idf = self._idf.get(term)
                f = tf.get(term, 0)
                if idf is None or f == 0:
                    continue
                denom = f + k1 * (1 - b + b * dl / max(1.0, self._avgdl))
                s += idf * (f * (k1 + 1)) / denom
            if s > 0:
                scores.append((cid, s))
        scores.sort(key=lambda x: -x[1])
        return scores[:top_k]


@dataclass
class InMemoryDense:
    """Adapter wrapping InMemoryIndex to the DenseIndex Protocol."""
    idx: InMemoryIndex

    def query(self, **kw):  # type: ignore[no-untyped-def]
        return self.idx.query_dense(**kw)


@dataclass
class InMemoryLexical:
    """Adapter wrapping InMemoryIndex to the LexicalIndex Protocol."""
    idx: InMemoryIndex

    def query(self, **kw):  # type: ignore[no-untyped-def]
        return self.idx.query_lexical(**kw)


class KeywordReranker:
    """Stand-in for BGE-reranker-v2-m3.

    Score range: [0.0, 1.0] strict. Computed from normalized keyword
    overlap plus a small phrase-presence bonus. No baseline floor — a
    chunk with zero overlap with the query scores 0.0, which is the
    honest signal (it shouldn't be promoted just because it survived
    retrieval). Wave A #10.
    """

    def score(
        self, *, query_text: str, chunks: list[tuple[ChunkId, str]],
    ) -> list[tuple[ChunkId, float]]:
        q_tokens = set(_tokenize(query_text))
        q_lower = query_text.lower()
        out: list[tuple[ChunkId, float]] = []
        for cid, text in chunks:
            t_tokens = set(_tokenize(text))
            if not q_tokens:
                out.append((cid, 0.0)); continue
            overlap = len(q_tokens & t_tokens) / len(q_tokens)
            phrase = 0.2 if q_lower[:40] in text.lower()[:300] else 0.0
            score = 0.8 * overlap + phrase
            out.append((cid, max(0.0, min(1.0, score))))
        return out
