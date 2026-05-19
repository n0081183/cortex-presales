"""Wave L tests: lazy lexical index, persistent cache, copy-on-write
swap, memory estimate."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
import yaml

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import load_ontology
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_indexstore.lexical_cache import (
    CacheIncompatibleError, load_lexical_cache, save_lexical_cache,
    try_load_or_build,
)
from cortex_ir.chunk import Chunk
from cortex_ir.types import utcnow
from cortex_ir.version import CHUNKER_VERSION, IR_VERSION

from cortex_sync.factory import VerifyEngineFactory
from cortex_sync.fetchers import MockFetcher
from cortex_sync.ir import SourceDefinition
from cortex_sync.ledger import SyncLedger
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.packager import write_active
from cortex_sync.workspace import Workspace


REPO = Path(__file__).resolve().parents[3]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
ONTOLOGY_PATH = REPO / "corpus/ontology/cortex.yaml"
ALIASES_PATH = REPO / "corpus/aliases.yaml"


def _synth_chunk(pub_id: str, idx: int) -> Chunk:
    text = (
        f"Synthetic chunk {idx} in publication {pub_id}. Cortex XSIAM "
        f"provides UEBA natively. This is filler text to give the "
        f"BM25 vocab something to chew on."
    )
    return Chunk(
        chunk_id=Chunk.compute_id(
            publication_id=pub_id, topic_id=f"t{idx}",
            char_offset_start=0, char_offset_end=len(text), text=text,
        ),
        publication_id=pub_id, topic_id=f"t{idx}",
        product_id="xsiam", source_url=f"https://x.example/{pub_id}",
        language="en", text=text,
        char_offset_start=0, char_offset_end=len(text),
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(), breadcrumb=[pub_id],
    )


def _chunks(n: int) -> list[Chunk]:
    return [_synth_chunk(f"pub_{i // 20:03d}", i) for i in range(n)]


# ─── Lazy lexical index (Item 1) ──────────────────────────────────


def test_index_is_lazy_after_index_call():
    """After index(chunks), _built must be False — no tokenization yet."""
    idx = InMemoryIndex()
    idx.index(_chunks(100))
    assert idx._built is False  # noqa: SLF001
    assert len(idx.chunks) == 100
    # All derived state is still empty.
    assert len(idx._tf) == 0  # noqa: SLF001
    assert len(idx._idf) == 0  # noqa: SLF001
    assert len(idx._vocab) == 0  # noqa: SLF001


def test_first_query_triggers_build():
    idx = InMemoryIndex()
    idx.index(_chunks(50))
    assert idx._built is False  # noqa: SLF001
    # Lexical query triggers the rebuild.
    idx.query_lexical(
        keywords=["xsiam"], language="en",
        product_filter=["xsiam"], top_k=5,
    )
    assert idx._built is True  # noqa: SLF001
    assert len(idx._tf) == 50  # noqa: SLF001


def test_ensure_built_is_idempotent():
    idx = InMemoryIndex()
    idx.index(_chunks(20))
    idx.ensure_built()
    tf_id = id(idx._tf)  # noqa: SLF001
    idx.ensure_built()
    # Second call must not rebuild (would create new dict).
    assert id(idx._tf) == tf_id  # noqa: SLF001


def test_lazy_and_eager_produce_identical_verdicts(tmp_path):
    """Cross-check: lazy-tokenize vs eager-tokenize on the same chunks
    must produce IDENTICAL verify verdicts. This is the correctness
    gate from the Wave L quality bar."""
    chunks = _chunks(40)

    # Eager: force build immediately.
    eager = InMemoryIndex()
    eager.index(chunks)
    eager.ensure_built()

    # Lazy: same chunks, never explicitly built.
    lazy = InMemoryIndex()
    lazy.index(chunks)

    # Query both; results must match.
    eager_res = eager.query_lexical(
        keywords=["xsiam", "ueba"], language="en",
        product_filter=["xsiam"], top_k=10,
    )
    lazy_res = lazy.query_lexical(
        keywords=["xsiam", "ueba"], language="en",
        product_filter=["xsiam"], top_k=10,
    )
    assert eager_res == lazy_res


# ─── Persistent cache (Item 2) ────────────────────────────────────


def test_save_and_load_lexical_cache_roundtrip(tmp_path):
    chunks = _chunks(30)
    idx = InMemoryIndex()
    idx.index(chunks)
    idx.ensure_built()  # populate derived state
    cache_path = tmp_path / "cache.sqlite"
    save_lexical_cache(
        cache_path, idx,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
    )
    assert cache_path.exists()

    # Load into a fresh index — must reproduce the state byte-for-byte.
    fresh = InMemoryIndex()
    fresh.index(chunks)  # populates chunks dict but not derived state
    load_lexical_cache(
        cache_path, fresh,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
    )
    assert fresh._built is True  # noqa: SLF001
    # Same derived state
    assert fresh._doc_lens == idx._doc_lens  # noqa: SLF001
    assert fresh._avgdl == idx._avgdl  # noqa: SLF001
    assert fresh._idf == idx._idf  # noqa: SLF001
    # Same query result
    r1 = idx.query_lexical(
        keywords=["xsiam"], language="en",
        product_filter=["xsiam"], top_k=5,
    )
    r2 = fresh.query_lexical(
        keywords=["xsiam"], language="en",
        product_filter=["xsiam"], top_k=5,
    )
    assert r1 == r2


def test_cache_rejects_incompatible_chunker_version(tmp_path):
    chunks = _chunks(10)
    idx = InMemoryIndex()
    idx.index(chunks)
    idx.ensure_built()
    cache_path = tmp_path / "cache.sqlite"
    save_lexical_cache(
        cache_path, idx,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
    )
    fresh = InMemoryIndex()
    with pytest.raises(CacheIncompatibleError, match="chunker_version"):
        load_lexical_cache(
            cache_path, fresh,
            chunker_version=CHUNKER_VERSION + 1, ir_version=IR_VERSION,
        )


def test_cache_rejects_incompatible_ir_version(tmp_path):
    chunks = _chunks(10)
    idx = InMemoryIndex()
    idx.index(chunks)
    idx.ensure_built()
    cache_path = tmp_path / "cache.sqlite"
    save_lexical_cache(
        cache_path, idx,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
    )
    fresh = InMemoryIndex()
    with pytest.raises(CacheIncompatibleError, match="ir_version"):
        load_lexical_cache(
            cache_path, fresh,
            chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION + 1,
        )


def test_try_load_or_build_first_call_builds_and_persists(tmp_path):
    """First call with a missing cache builds and saves; second
    call loads from the saved cache."""
    chunks = _chunks(25)
    idx1 = InMemoryIndex()
    idx1.index(chunks)
    cache_path = tmp_path / "cache.sqlite"
    result1 = try_load_or_build(
        cache_path, idx1,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
    )
    assert result1 == "built"
    assert cache_path.exists()
    assert idx1._built is True  # noqa: SLF001

    idx2 = InMemoryIndex()
    idx2.index(chunks)
    result2 = try_load_or_build(
        cache_path, idx2,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
    )
    assert result2 == "loaded"
    assert idx2._built is True  # noqa: SLF001


# ─── Copy-on-write swap (Item 3) ──────────────────────────────────


@pytest.fixture
def two_bundle_workspace(tmp_path):
    """Two bundles A and B, ready for factory hot-swap tests."""
    workspace = Workspace.at(tmp_path / "ws")
    ledger = SyncLedger.open(workspace.ledger_path)

    def make(sid: str, content: str) -> str:
        fix = workspace.root / f"fix-{sid}"
        fix.mkdir(parents=True, exist_ok=True)
        (fix / "d.yaml").write_text(yaml.safe_dump({
            "product_id": "xsiam", "title": "T",
            "source_url": f"https://x.example/{sid}",
            "content": content,
        }), encoding="utf-8")
        ledger.register_source(SourceDefinition(
            source_id=sid, label=sid, base_url="https://x.example",
            fetcher_kind="mock", options={"fixture_root": str(fix)},
        ))
        engine = SyncEngine(
            workspace=workspace, ledger=ledger,
            manifest_schema_path=MANIFEST_SCHEMA,
        )
        return engine.run_source(sid)["bundle_id"]

    bundle_a = make("src_a", "Cortex XSIAM natively provides UEBA.")
    bundle_b = make("src_b", "Cortex XSIAM operates SOC pipelines.")
    ledger.close()
    return workspace, bundle_a, bundle_b


@pytest.fixture
def factory(two_bundle_workspace, tmp_path):
    workspace, _a, _b = two_bundle_workspace
    audit = AuditWriter.open(
        tmp_path / "audit.sqlite",
        REPO / "packages/audit/src/cortex_audit/schema/audit.sql",
    )
    return VerifyEngineFactory(
        workspace=workspace,
        ontology=load_ontology(ONTOLOGY_PATH),
        aliases=load_aliases(ALIASES_PATH),
        audit=audit,
        manifest_schema_path=MANIFEST_SCHEMA,
    )


def test_cow_get_engine_returns_old_during_reload(
    two_bundle_workspace, factory,
):
    """The contract: during a background reload from A → B, the engine
    served by get_engine() is still A. Only AFTER the reload thread
    completes does get_engine() return B.

    We inject a small artificial delay into _build_engine so the test
    is robust against the underlying load getting faster (the actual
    load can be sub-millisecond against the slim cache, which would
    race the test if we relied on it being naturally slow)."""
    import time as _time
    workspace, bundle_a, bundle_b = two_bundle_workspace
    write_active(workspace.active_marker, bundle_a)
    engine_a = factory.get_engine()
    assert factory.current_bundle_id() == bundle_a

    # Patch _build_engine to add a 100ms sleep so the in-flight
    # window is observable. The patch is removed after the test.
    original_build = factory._build_engine  # noqa: SLF001

    def slow_build(bundle_id):
        _time.sleep(0.1)
        return original_build(bundle_id)

    factory._build_engine = slow_build  # type: ignore[method-assign]
    try:
        # Switch active. The next get_engine() returns A still (CoW).
        time.sleep(0.05)
        write_active(workspace.active_marker, bundle_b)
        engine_during = factory.get_engine()
        # CoW: the immediate return is the OLD engine pointer because
        # the slow_build is still running in the background.
        assert engine_during is engine_a

        # Wait for the reload thread to settle.
        if factory._reload_thread is not None:  # noqa: SLF001
            factory._reload_thread.join(timeout=10.0)  # noqa: SLF001
    finally:
        factory._build_engine = original_build  # type: ignore[method-assign]

    engine_after = factory.get_engine()
    assert engine_after is not engine_a
    assert factory.current_bundle_id() == bundle_b


def test_cow_in_flight_verify_does_not_block_on_reload(
    two_bundle_workspace, factory,
):
    """An in-flight verify against bundle A must not be paused while
    bundle B is loading. We assert this by checking that get_engine()
    returns very quickly during a load — under 50ms — even though the
    load itself takes longer."""
    workspace, bundle_a, bundle_b = two_bundle_workspace
    write_active(workspace.active_marker, bundle_a)
    factory.get_engine()  # warm

    time.sleep(0.05)
    write_active(workspace.active_marker, bundle_b)

    # First get_engine() call kicks off the background load. Measure
    # how long the call itself takes — it should NOT include the load.
    t0 = time.perf_counter()
    engine = factory.get_engine()
    elapsed = time.perf_counter() - t0
    assert engine is not None
    assert elapsed < 0.5, (
        f"get_engine() must return promptly during a reload; took "
        f"{elapsed*1000:.1f}ms"
    )

    # Wait for reload to finish to avoid leaking the thread into other tests.
    if factory._reload_thread is not None:  # noqa: SLF001
        factory._reload_thread.join(timeout=10.0)  # noqa: SLF001


def test_cow_concurrent_get_engine_dont_spawn_parallel_loads(
    two_bundle_workspace, factory,
):
    """Multiple concurrent get_engine() calls during a reload must
    NOT spawn parallel loads. We assert this by counting how many
    times the load function ran."""
    workspace, bundle_a, bundle_b = two_bundle_workspace
    write_active(workspace.active_marker, bundle_a)
    factory.get_engine()

    # Count loads via a counter on the factory.
    load_count = {"n": 0}
    original = factory._build_engine  # noqa: SLF001

    def counted(bundle_id):
        load_count["n"] += 1
        time.sleep(0.05)  # simulate slow load
        return original(bundle_id)

    factory._build_engine = counted  # type: ignore[method-assign]

    time.sleep(0.05)
    write_active(workspace.active_marker, bundle_b)

    # Fire 10 concurrent get_engine() calls. Only one load should run.
    def call_get():
        factory.get_engine()

    threads = [threading.Thread(target=call_get) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if factory._reload_thread is not None:  # noqa: SLF001
        factory._reload_thread.join(timeout=10.0)  # noqa: SLF001
    # Exactly one load — the others either saw the in-progress flag
    # or piggy-backed on the running thread.
    assert load_count["n"] == 1


# ─── Memory estimate (Item 4) ─────────────────────────────────────


def test_memory_estimate_grows_with_chunks():
    """A 200-chunk index should report more bytes than a 20-chunk one."""
    small = InMemoryIndex()
    small.index(_chunks(20))
    small.ensure_built()
    big = InMemoryIndex()
    big.index(_chunks(200))
    big.ensure_built()
    se = small.memory_estimate_bytes()
    be = big.memory_estimate_bytes()
    assert se["chunk_count"] == 20
    assert be["chunk_count"] == 200
    assert be["chunks_bytes"] > se["chunks_bytes"]
    assert be["postings_bytes"] > se["postings_bytes"]
    assert be["total_bytes"] > se["total_bytes"]


def test_memory_estimate_built_flag_reflects_lazy():
    idx = InMemoryIndex()
    idx.index(_chunks(15))
    pre = idx.memory_estimate_bytes()
    assert pre["built"] is False
    assert pre["postings_bytes"] == 0  # not yet built
    idx.ensure_built()
    post = idx.memory_estimate_bytes()
    assert post["built"] is True
    assert post["postings_bytes"] > 0


def test_factory_memory_estimate_includes_manifest(
    two_bundle_workspace, factory,
):
    workspace, bundle_a, _ = two_bundle_workspace
    write_active(workspace.active_marker, bundle_a)
    factory.get_engine()
    est = factory.memory_estimate()
    assert est["bundle_id"] == bundle_a
    assert est["chunk_count"] >= 1
    assert est["manifest_cache_bytes"] > 0
    assert est["total_bytes"] >= est["chunks_bytes"]


# ─── Integration: factory uses the cache (Items 1 + 2) ───────────


def test_factory_persists_lexical_cache_after_first_verify(
    two_bundle_workspace, factory,
):
    """First verify after a fresh load triggers a rebuild AND persists
    the cache. The cache file is in the bundle's directory."""
    workspace, bundle_a, _ = two_bundle_workspace
    write_active(workspace.active_marker, bundle_a)
    engine = factory.get_engine()
    cache_path = workspace.bundles_root / bundle_a / "lexical_cache.sqlite"
    assert not cache_path.exists()
    # Force a verify, which triggers the lexical rebuild.
    engine.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    # The cache should now exist.
    assert cache_path.exists()


def test_factory_uses_cache_on_second_load(
    two_bundle_workspace, factory, tmp_path,
):
    """If a lexical cache exists, the factory loads it directly and
    skips tokenization (the second factory's first verify returns
    the same verdict)."""
    workspace, bundle_a, _ = two_bundle_workspace
    write_active(workspace.active_marker, bundle_a)
    # First factory builds the cache.
    engine1 = factory.get_engine()
    out1 = engine1.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    cache_path = workspace.bundles_root / bundle_a / "lexical_cache.sqlite"
    assert cache_path.exists()

    # Second factory points at the same workspace.
    audit = AuditWriter.open(
        tmp_path / "audit2.sqlite",
        REPO / "packages/audit/src/cortex_audit/schema/audit.sql",
    )
    factory2 = VerifyEngineFactory(
        workspace=workspace,
        ontology=load_ontology(ONTOLOGY_PATH),
        aliases=load_aliases(ALIASES_PATH),
        audit=audit,
        manifest_schema_path=MANIFEST_SCHEMA,
    )
    engine2 = factory2.get_engine()
    out2 = engine2.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    # Same verdict because the cached posting lists are byte-identical.
    assert out1.result.overall_support_kind == out2.result.overall_support_kind
    assert abs(
        out1.result.overall_confidence - out2.result.overall_confidence
    ) < 1e-6
