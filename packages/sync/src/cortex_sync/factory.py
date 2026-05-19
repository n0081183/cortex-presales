"""VerifyEngineFactory — bridge between SYNC's active bundle and a
running VerifyEngine.

Reads `<workspace>/active.txt`, loads `bundles/<bundle_id>/manifest.sqlite`,
and produces a VerifyEngine ready to answer requirements. Supports
hot-swap: when SYNC switches the active bundle, the running engine
picks up the new one without process restart.

Three triggers for reloading:

  1. Check-on-each-call:   default. `get_engine()` stats active.txt;
                          on mtime change it kicks off a reload.
                          Cheap (one stat per verify call) and works
                          everywhere — including threads and Windows.

  2. SIGUSR1:              optional. `install_signal_handler()`
                          registers a handler that sets a reload-
                          requested flag.

  3. request_reload():     explicit programmatic trigger.

**Copy-on-write semantics (Wave L).** The reload runs in a background
thread. While it runs, `get_engine()` continues to return the OLD
engine — in-flight verifies are never blocked by a load. Once the
new engine is ready, the factory atomically swaps the pointer; the
NEXT `get_engine()` call returns the new engine. Outstanding verifies
drain naturally against their already-acquired engine reference.

**Lazy + cached lexical index (Wave L).** The InMemoryIndex starts
empty of derived state; bundle load only stores chunks. If a cached
`lexical_cache.sqlite` lives alongside the bundle's manifest, it's
loaded directly (skipping tokenization). Otherwise the rebuild
happens on first query, and the result is persisted for the next
process load.
"""
from __future__ import annotations

import logging
import signal
import threading
from pathlib import Path
from typing import Callable

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import AliasMap
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import ProductOntology
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_indexstore.lexical_cache import try_load_or_build
from cortex_ir.version import CHUNKER_VERSION, IR_VERSION
from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

from cortex_sync.packager import read_active
from cortex_sync.workspace import Workspace


log = logging.getLogger(__name__)


class VerifyEngineFactory:
    """Loads the active bundle into a VerifyEngine.

    Thread-safe via copy-on-write: `get_engine()` returns the current
    engine reference without taking any lock. Reload work happens in
    a background thread and only takes the lock when atomically
    swapping the engine pointer.
    """

    def __init__(
        self,
        workspace: Workspace,
        ontology: ProductOntology,
        aliases: AliasMap,
        audit: AuditWriter,
        manifest_schema_path: Path,
        verify_config: VerifyConfig | None = None,
    ):
        self.workspace = workspace
        self.ontology = ontology
        self.aliases = aliases
        self.audit = audit
        self.manifest_schema_path = Path(manifest_schema_path)
        self.verify_config = verify_config or VerifyConfig()

        # _swap_lock is held briefly for atomic pointer updates only.
        self._swap_lock = threading.Lock()
        # _reload_lock prevents two concurrent reloads of the same
        # bundle (a stampede on first miss). Held for the duration of
        # the load — but get_engine() does NOT block on it.
        self._reload_lock = threading.Lock()
        self._active_bundle_id: str | None = None
        self._engine: VerifyEngine | None = None
        self._active_marker_mtime: float | None = None
        self._reload_requested = threading.Event()
        # When True, a background reload is in flight. New get_engine()
        # calls during this window return the OLD engine.
        self._reload_in_progress = threading.Event()
        # For tests / shutdown: track the running reload thread.
        self._reload_thread: threading.Thread | None = None

    # ─── Public API ───────────────────────────────────────────────

    def get_engine(self) -> VerifyEngine:
        """Return a VerifyEngine pointing at the currently-active
        bundle.

        Non-blocking: if active.txt changed since the last call AND
        no reload is already in flight, a background reload is kicked
        off. The current engine reference is returned immediately
        (or RuntimeError if there's no current engine and no in-flight
        load to wait for).
        """
        self._maybe_kick_reload()
        # If we have a current engine, return it without waiting.
        if self._engine is not None:
            return self._engine
        # No engine at all and a reload may be in flight — wait briefly
        # for the first load to complete on startup. After that the
        # caller's loop should see _engine populated.
        if self._reload_thread is not None and self._reload_thread.is_alive():
            self._reload_thread.join(timeout=30.0)
        if self._engine is None:
            raise RuntimeError(
                "no active bundle: workspace has no active.txt or "
                "points at a non-existent bundle"
            )
        return self._engine

    def current_bundle_id(self) -> str | None:
        return self._active_bundle_id

    def request_reload(self) -> None:
        """Force a reload on the next get_engine() call.

        Useful when active.txt was changed in a way the mtime check
        might miss (very-fast switches, coarse-mtime filesystems).
        """
        self._reload_requested.set()

    def install_signal_handler(
        self, sig: int = signal.SIGUSR1,
    ) -> None:
        """Register a SIGUSR1 handler that triggers a reload."""
        if not hasattr(signal, "SIGUSR1"):
            log.warning("SIGUSR1 unavailable on this platform")
            return
        signal.signal(sig, self._on_signal)

    def close(self) -> None:
        """Release resources. The audit writer is owned by the caller
        and not closed here."""
        if self._reload_thread is not None and self._reload_thread.is_alive():
            self._reload_thread.join(timeout=5.0)
        self._engine = None

    def memory_estimate(self) -> dict:
        """Best-effort byte estimate of the resident engine state.

        Returns a dict with the same shape as
        `InMemoryIndex.memory_estimate_bytes()` plus a top-level
        `manifest_cache_bytes` rough estimate and `total_bytes`.
        Used by the status API to surface "active bundle is using
        ~450MB" without requiring psutil.
        """
        eng = self._engine
        if eng is None:
            return {"total_bytes": 0, "bundle_id": None}
        # The factory built the engine with InMemoryDense/Lexical
        # wrapping the same InMemoryIndex instance.
        idx_estimate: dict = {}
        for attr in ("dense", "lexical"):
            wrapper = getattr(eng, attr, None)
            if wrapper is not None and hasattr(wrapper, "idx"):
                idx_estimate = wrapper.idx.memory_estimate_bytes()
                break
        # SQLite cache: query the pragma if we can; default 2MB.
        manifest_cache_bytes = 2 * 1024 * 1024
        try:
            if eng.manifest is not None:
                page_size = eng.manifest._conn.execute(  # noqa: SLF001
                    "PRAGMA page_size",
                ).fetchone()[0]
                cache_pages = eng.manifest._conn.execute(  # noqa: SLF001
                    "PRAGMA cache_size",
                ).fetchone()[0]
                if cache_pages < 0:
                    # Negative = KiB; absolute value already bytes/1024
                    manifest_cache_bytes = abs(cache_pages) * 1024
                else:
                    manifest_cache_bytes = cache_pages * page_size
        except Exception:  # noqa: BLE001
            pass
        total = (
            idx_estimate.get("total_bytes", 0) + manifest_cache_bytes
        )
        return {
            "bundle_id": self._active_bundle_id,
            "chunks_bytes": idx_estimate.get("chunks_bytes", 0),
            "postings_bytes": idx_estimate.get("postings_bytes", 0),
            "vocab_bytes": idx_estimate.get("vocab_bytes", 0),
            "manifest_cache_bytes": manifest_cache_bytes,
            "total_bytes": total,
            "lexical_built": idx_estimate.get("built", False),
            "chunk_count": idx_estimate.get("chunk_count", 0),
        }

    # ─── Internals ────────────────────────────────────────────────

    def _on_signal(self, signum, frame) -> None:  # noqa: D401
        log.info("reload requested via signal %d", signum)
        self._reload_requested.set()

    def _maybe_kick_reload(self) -> None:
        """Decide whether a reload is needed and, if so, kick off a
        background load. NEVER blocks the caller."""
        marker = self.workspace.active_marker
        if not marker.exists():
            # Drop any existing engine; nothing to reload to.
            with self._swap_lock:
                self._engine = None
                self._active_bundle_id = None
                self._active_marker_mtime = None
            return

        try:
            mtime = marker.stat().st_mtime
        except FileNotFoundError:
            return

        forced = self._reload_requested.is_set()
        if (
            not forced
            and self._engine is not None
            and self._active_marker_mtime == mtime
        ):
            return  # nothing changed

        # Need a reload. Don't spin one up if one is already running.
        if self._reload_in_progress.is_set():
            return
        # Compute the target bundle here before launching the thread
        # so we can record the mtime atomically with the kickoff.
        target_bundle = read_active(marker)
        if target_bundle is None:
            with self._swap_lock:
                self._engine = None
                self._active_bundle_id = None
                self._active_marker_mtime = mtime
                self._reload_requested.clear()
            return
        if (
            not forced
            and target_bundle == self._active_bundle_id
            and self._engine is not None
        ):
            # Same bundle, just an mtime touch (idempotent switch
            # to the already-active bundle). Update mtime, no reload.
            self._active_marker_mtime = mtime
            return

        # Kick off background reload.
        self._reload_in_progress.set()
        self._reload_requested.clear()
        self._reload_thread = threading.Thread(
            target=self._background_reload,
            args=(target_bundle, mtime),
            daemon=True,
            name=f"factory-reload-{target_bundle[:8]}",
        )
        self._reload_thread.start()

    def _background_reload(
        self, target_bundle: str, marker_mtime: float,
    ) -> None:
        """Build a new engine for `target_bundle` and atomically swap
        the pointer."""
        # Serialize reloads via _reload_lock so a stampede of
        # back-to-back mtime ticks doesn't spawn parallel loads.
        with self._reload_lock:
            try:
                new_engine = self._build_engine(target_bundle)
            except FileNotFoundError as e:
                log.error(
                    "active bundle %s points at missing files: %r",
                    target_bundle, e,
                )
                with self._swap_lock:
                    self._engine = None
                    self._active_bundle_id = None
                self._reload_in_progress.clear()
                return
            except Exception:  # noqa: BLE001
                log.exception(
                    "reload to bundle %s failed; keeping previous",
                    target_bundle,
                )
                self._reload_in_progress.clear()
                return
            # Atomic pointer swap. In-flight verifies are unaffected;
            # they already hold a reference to the old engine.
            with self._swap_lock:
                self._engine = new_engine
                self._active_bundle_id = target_bundle
                self._active_marker_mtime = marker_mtime
            log.info(
                "swap complete: now serving bundle %s", target_bundle,
            )
        self._reload_in_progress.clear()

    def _build_engine(self, bundle_id: str) -> VerifyEngine:
        """Open the bundle's manifest.sqlite and build a VerifyEngine.

        Uses the lexical cache when available (Wave L item 2): if
        `bundles/<bundle_id>/lexical_cache.sqlite` exists and matches
        (chunker_version, ir_version), BOTH the chunks dict AND the
        derived state are loaded directly from the cache — skipping
        `manifest.iter_chunks()` entirely. This is the warm path
        that makes 10k-chunk loads tractable.

        On cache miss the load is still fast — we don't tokenize at
        load time — and the first query lazily rebuilds + persists
        the cache (including chunks) so the NEXT process gets the
        warm path.

        **Compatibility check (post-audit):** when ``manifest.yaml``
        is present alongside ``manifest.sqlite``, we revalidate the
        ``IndexBundleManifest`` against the pinned version constants
        and refuse to load if the bundle was built against a
        different (ir/chunker/rules/ontology/aliases)_version. The
        packager already checks this at *import* time, but bundles
        can also arrive via rsync, mounted volumes, or hand-copies,
        so re-checking at activation is cheap insurance against
        running on stale or future indices.
        """
        bundle_dir = self.workspace.bundles_root / bundle_id
        manifest_path = bundle_dir / "manifest.sqlite"
        if not manifest_path.exists():
            raise FileNotFoundError(manifest_path)

        # Defense-in-depth compatibility check. The packager validates
        # at import; we re-validate at activation in case the bundle
        # arrived through another channel.
        manifest_yaml = bundle_dir / "manifest.yaml"
        if manifest_yaml.exists():
            try:
                import yaml as _yaml
                from cortex_ir.bundle import IndexBundleManifest
                with open(manifest_yaml, encoding="utf-8") as f:
                    ibm = IndexBundleManifest.model_validate(
                        _yaml.safe_load(f),
                    )
                compatible, issues = ibm.is_compatible()
                if not compatible:
                    raise RuntimeError(
                        f"bundle {bundle_id} is not compatible with "
                        f"this engine build: {', '.join(issues)}. "
                        f"Rebuild the bundle or roll back the engine."
                    )
            except RuntimeError:
                raise
            except Exception as e:  # noqa: BLE001
                # Don't fail-closed on a malformed manifest.yaml —
                # the manifest.sqlite is the real source of truth.
                # Log loudly so ops can fix the side-car.
                log.warning(
                    "could not validate %s manifest.yaml: %r — "
                    "loading anyway", bundle_id, e,
                )

        manifest = ManifestStore.open(manifest_path, self.manifest_schema_path)
        cache_path = bundle_dir / "lexical_cache.sqlite"

        idx = InMemoryIndex()
        cache_loaded = False
        try:
            from cortex_indexstore.lexical_cache import load_lexical_cache
            load_lexical_cache(
                cache_path, idx,
                chunker_version=CHUNKER_VERSION,
                ir_version=IR_VERSION,
            )
            cache_loaded = True
            log.info(
                "loaded lexical cache for %s (skipped iter_chunks)",
                bundle_id,
            )
        except FileNotFoundError:
            log.debug("no lexical cache for %s; will build lazily", bundle_id)
        except Exception as e:  # noqa: BLE001
            log.warning(
                "lexical cache rejected for %s: %r — will rebuild",
                bundle_id, e,
            )

        if not cache_loaded:
            # Cold path: pull chunks from manifest, store in index.
            # Tokenization is still deferred (lazy build on first query).
            chunks = manifest.iter_chunks()
            idx.index(chunks)
            # Wrap the rebuild so the first query persists the cache
            # for next time.
            original_rebuild = idx._rebuild  # noqa: SLF001
            cache_save_done = {"done": False}

            def _rebuild_and_persist():
                original_rebuild()
                if not cache_save_done["done"]:
                    cache_save_done["done"] = True
                    try:
                        from cortex_indexstore.lexical_cache import (
                            save_lexical_cache,
                        )
                        save_lexical_cache(
                            cache_path, idx,
                            chunker_version=CHUNKER_VERSION,
                            ir_version=IR_VERSION,
                        )
                        log.info(
                            "persisted lexical cache for %s", bundle_id,
                        )
                    except OSError as e:
                        log.warning(
                            "failed to persist lexical cache for %s: %r",
                            bundle_id, e,
                        )

            idx._rebuild = _rebuild_and_persist  # type: ignore[method-assign]

        return VerifyEngine(
            ontology=self.ontology, aliases=self.aliases,
            dense=InMemoryDense(idx=idx),
            lexical=InMemoryLexical(idx=idx),
            reranker=KeywordReranker(),
            manifest=manifest, audit=self.audit,
            config=self.verify_config,
        )
