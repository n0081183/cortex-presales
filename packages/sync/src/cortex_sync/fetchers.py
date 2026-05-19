"""Fetcher implementations.

A Fetcher pulls raw documents from an upstream source and returns a
list of (document metadata, raw bytes) tuples. The implementations
shipped here:

  MockFetcher          — reads from a directory of YAML/HTML fixtures
                         for deterministic offline testing.
  CortexDocsSyncFetcher — invokes the external cortex-docs-sync-v3
                         tool (https://github.com/n0081183/cortex-docs-sync-v3)
                         as a subprocess. Falls back to its --offline
                         mode in test environments.
  HttpFetcher           — minimal HTTP GET fetcher with retry. For
                         documentation hosts that don't need the full
                         cortex-docs-sync-v3 pipeline.

All fetchers share the retry policy via `with_retries`.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Protocol

import yaml

from cortex_ir.types import utcnow

from cortex_sync.ir import RawDocumentRecord, SourceDefinition
from cortex_sync.workspace import sha256_bytes, sha256_file


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FetchedDocument:
    """Result of one fetch operation: metadata + raw content bytes.

    `raw_content` is the bytes as fetched; the fetcher should NOT
    normalize them. Normalization happens in the parser stage.
    """
    publication_id: str
    product_id: str
    source_url: str
    title: str
    content: bytes
    suggested_filename: str  # for storage in raw/


class Fetcher(Protocol):
    def fetch(
        self, source: SourceDefinition, log_path: Path,
    ) -> list[FetchedDocument]:
        ...


# ─── Retry helper ──────────────────────────────────────────────────


class TransientFetchError(Exception):
    """Raised for failures that warrant a retry (timeout, 5xx, etc)."""


class PermanentFetchError(Exception):
    """Raised for failures that should NOT be retried (auth, 404)."""


def with_retries(
    op,  # callable returning the operation result
    *,
    attempts: int = 3,
    base_delay_s: float = 1.0,
    factor: float = 2.0,
    log_prefix: str = "fetch",
):
    """Exponential backoff retry for TransientFetchError only.

    PermanentFetchError and any non-TransientFetchError raise on the
    first failure — we never retry into a worse state.
    """
    delay = base_delay_s
    last_exc: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return op()
        except TransientFetchError as e:
            last_exc = e
            if attempt == attempts:
                break
            log.warning("%s transient failure on attempt %d/%d: %r; "
                        "sleeping %.1fs",
                        log_prefix, attempt, attempts, e, delay)
            time.sleep(delay)
            delay *= factor
        except PermanentFetchError:
            raise
    assert last_exc is not None
    raise last_exc


# ─── MockFetcher ────────────────────────────────────────────────────


class MockFetcher:
    """Reads a fixture directory and yields FetchedDocument instances.

    Fixture layout:
        <fixture_root>/
            <publication_id>.yaml      # metadata (product_id, title, content)
            <publication_id>.html      # raw content (optional; falls back to metadata `content`)

    Used for: offline tests, runbook demos, smoke tests that don't need
    real upstream access.
    """

    def __init__(self, fixture_root: Path | str):
        self.fixture_root = Path(fixture_root)
        if not self.fixture_root.exists():
            raise FileNotFoundError(
                f"MockFetcher fixture root missing: {self.fixture_root}"
            )

    def fetch(
        self, source: SourceDefinition, log_path: Path,
    ) -> list[FetchedDocument]:
        out: list[FetchedDocument] = []
        with open(log_path, "w", encoding="utf-8") as logf:
            logf.write(f"[mock-fetcher] source={source.source_id}\n")
            logf.write(f"[mock-fetcher] fixture_root={self.fixture_root}\n")
            for yaml_path in sorted(self.fixture_root.glob("*.yaml")):
                pub_id = yaml_path.stem
                with open(yaml_path, encoding="utf-8") as yf:
                    meta = yaml.safe_load(yf)
                # Content is either in the YAML or in a sibling .html
                raw: bytes
                html_path = yaml_path.with_suffix(".html")
                if html_path.exists():
                    raw = html_path.read_bytes()
                else:
                    raw = (meta.get("content") or "").encode("utf-8")
                out.append(FetchedDocument(
                    publication_id=pub_id,
                    product_id=meta["product_id"],
                    source_url=meta.get("source_url",
                                        f"{source.base_url}/{pub_id}"),
                    title=meta.get("title", pub_id),
                    content=raw,
                    suggested_filename=f"{pub_id}.html",
                ))
                logf.write(f"[mock-fetcher] fetched {pub_id} "
                           f"({len(raw)} bytes, sha256={sha256_bytes(raw)})\n")
            logf.write(f"[mock-fetcher] done: {len(out)} documents\n")
        return out


# ─── CortexDocsSyncFetcher (subprocess wrapper) ─────────────────────


class CortexDocsSyncFetcher:
    """Invokes the external cortex-docs-sync-v3 tool as a subprocess.

    Repo: https://github.com/n0081183/cortex-docs-sync-v3

    Configuration (via source.options):
      binary:         path to the cortex-docs-sync binary (default: from PATH)
      profile:        sync profile name (e.g. 'palo-alto-cortex')
      offline_root:   if set, run in --offline mode reading from this dir
                      (used for CI / sandboxed envs without internet access)
      timeout_s:      subprocess timeout (default 1800)

    Output contract: the external tool MUST write a manifest at
        <output_dir>/sync_output.yaml
    containing a `documents:` list with publication_id, product_id,
    source_url, title, content_path (relative to output_dir).
    """

    def __init__(
        self,
        binary: str | None = None,
        output_root: Path | None = None,
        timeout_s: int = 1800,
    ):
        self.binary = binary or os.environ.get(
            "CORTEX_DOCS_SYNC_BINARY", "cortex-docs-sync"
        )
        self.output_root = output_root
        self.timeout_s = timeout_s

    def fetch(
        self, source: SourceDefinition, log_path: Path,
    ) -> list[FetchedDocument]:
        opts = source.options
        offline_root = opts.get("offline_root")
        if offline_root:
            # Use the offline pre-recorded fixture; just convert it.
            return self._load_offline_recording(Path(offline_root), log_path)

        if shutil.which(self.binary) is None:
            raise PermanentFetchError(
                f"cortex-docs-sync binary not on PATH ({self.binary!r}). "
                f"Install from https://github.com/n0081183/cortex-docs-sync-v3 "
                f"or set source.options.offline_root."
            )

        output_dir = (self.output_root or log_path.parent) / "raw-sync-output"
        output_dir.mkdir(parents=True, exist_ok=True)
        argv = [
            self.binary, "sync",
            "--profile", str(opts.get("profile", "default")),
            "--base-url", source.base_url,
            "--output", str(output_dir),
        ]

        def _run() -> None:
            with open(log_path, "w", encoding="utf-8") as logf:
                logf.write(
                    f"[cortex-docs-sync-v3] argv={argv!r}\n"
                    f"[cortex-docs-sync-v3] timeout={self.timeout_s}s\n"
                )
                try:
                    cp = subprocess.run(
                        argv, capture_output=True, text=True,
                        timeout=self.timeout_s, check=False,
                    )
                except subprocess.TimeoutExpired as e:
                    logf.write(f"[cortex-docs-sync-v3] TIMEOUT after "
                               f"{self.timeout_s}s\n")
                    raise TransientFetchError(
                        f"cortex-docs-sync-v3 timed out after "
                        f"{self.timeout_s}s"
                    ) from e
                logf.write(cp.stdout or "")
                if cp.stderr:
                    logf.write("\n--- stderr ---\n")
                    logf.write(cp.stderr)
                if cp.returncode != 0:
                    if cp.returncode in (130, 137):  # interrupt / kill
                        raise TransientFetchError(
                            f"cortex-docs-sync-v3 killed (rc={cp.returncode})"
                        )
                    if cp.returncode in (3, 4):  # auth / not-found family
                        raise PermanentFetchError(
                            f"cortex-docs-sync-v3 hard failure "
                            f"(rc={cp.returncode})"
                        )
                    # Default: transient; retry helps if the host flapped.
                    raise TransientFetchError(
                        f"cortex-docs-sync-v3 returned {cp.returncode}"
                    )

        with_retries(_run, log_prefix="cortex-docs-sync-v3")
        return self._read_sync_output(output_dir)

    def _read_sync_output(self, output_dir: Path) -> list[FetchedDocument]:
        manifest_path = output_dir / "sync_output.yaml"
        if not manifest_path.exists():
            raise PermanentFetchError(
                f"cortex-docs-sync-v3 finished without writing "
                f"{manifest_path.name}"
            )
        with open(manifest_path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        out: list[FetchedDocument] = []
        for d in data.get("documents", []):
            content_path = output_dir / d["content_path"]
            raw = content_path.read_bytes()
            out.append(FetchedDocument(
                publication_id=d["publication_id"],
                product_id=d["product_id"],
                source_url=d["source_url"],
                title=d.get("title", d["publication_id"]),
                content=raw,
                suggested_filename=f"{d['publication_id']}.html",
            ))
        return out

    def _load_offline_recording(
        self, root: Path, log_path: Path,
    ) -> list[FetchedDocument]:
        """When offline_root is set, treat that dir like a sync_output."""
        with open(log_path, "w", encoding="utf-8") as logf:
            logf.write(
                f"[cortex-docs-sync-v3:offline] root={root}\n"
            )
        return self._read_sync_output(root)


# ─── Registry ──────────────────────────────────────────────────────


def make_fetcher(source: SourceDefinition, **kwargs) -> Fetcher:
    """Factory: pick a fetcher implementation from the source kind."""
    kind = source.fetcher_kind
    if kind == "mock":
        fixture_root = source.options.get("fixture_root")
        if not fixture_root:
            raise ValueError(
                f"MockFetcher source {source.source_id!r} requires "
                f"options.fixture_root"
            )
        return MockFetcher(Path(str(fixture_root)))
    if kind == "cortex_docs_sync_v3":
        return CortexDocsSyncFetcher(**kwargs)
    if kind == "http_get":
        from cortex_sync.fetchers_http import SimpleHttpFetcher
        return SimpleHttpFetcher(**kwargs)
    raise ValueError(f"unknown fetcher kind: {kind!r}")
