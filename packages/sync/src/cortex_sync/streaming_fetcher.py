"""Streaming cortex-docs-sync-v3 wrapper.

Replaces the blocking subprocess.run() pattern with a Popen + line-by-
line stdout reader that surfaces per-document progress events as they
happen. This matters in production: a 30-minute sync of 5000 docs is
opaque without a heartbeat, and a per-doc failure becomes invisible
until the whole run dies.

Wire protocol (one JSON object per line on the binary's stdout):

    {"event":"start","total":N}
    {"event":"document","publication_id":"...","status":"fetched"}
    {"event":"document","publication_id":"...","status":"failed",
     "error":"503 Service Unavailable","attempts":3}
    {"event":"document","publication_id":"...","status":"retrying",
     "attempt":2}
    {"event":"done","fetched":F,"failed":N-F}

Non-JSON lines are passed through to the sync log (operators can put
non-event progress text there). Unknown event names are recorded but
ignored for state.

A `progress_callback` is invoked for every event; the ledger uses it
to update the run's payload_json with `{progress: {fetched, failed,
total, last_publication, last_status}}`.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from cortex_sync.fetchers import (
    CortexDocsSyncFetcher, FetchedDocument, PermanentFetchError,
    TransientFetchError, with_retries,
)
from cortex_sync.ir import SourceDefinition


log = logging.getLogger(__name__)


ProgressCallback = Callable[[dict], None]


@dataclass
class StreamingProgress:
    """Cumulative state for one streaming sync run."""
    total: int = 0
    fetched: int = 0
    failed: int = 0
    retried: int = 0
    last_publication: str | None = None
    last_status: str | None = None
    failed_publications: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "total": self.total,
            "fetched": self.fetched,
            "failed": self.failed,
            "retried": self.retried,
            "last_publication": self.last_publication,
            "last_status": self.last_status,
            "failed_publications": list(self.failed_publications),
        }


class StreamingCortexDocsSyncFetcher:
    """Same Fetcher Protocol as CortexDocsSyncFetcher; streams progress.

    Drop-in upgrade path:
      - same source.options shape (`binary`, `profile`, `offline_root`,
        `timeout_s`)
      - additional `progress_callback` injected at construction time
        (None = no callback, identical to the non-streaming variant)
    """

    def __init__(
        self,
        binary: str | None = None,
        output_root: Path | None = None,
        timeout_s: int = 1800,
        progress_callback: ProgressCallback | None = None,
    ):
        self.binary = binary or os.environ.get(
            "CORTEX_DOCS_SYNC_BINARY", "cortex-docs-sync",
        )
        self.output_root = output_root
        self.timeout_s = timeout_s
        self.progress_callback = progress_callback

    def fetch(
        self, source: SourceDefinition, log_path: Path,
    ) -> list[FetchedDocument]:
        opts = source.options
        if opts.get("offline_root"):
            # Offline path: no progress events to stream, just read.
            base = CortexDocsSyncFetcher(
                binary=self.binary, output_root=self.output_root,
                timeout_s=self.timeout_s,
            )
            return base.fetch(source, log_path)

        if shutil.which(self.binary) is None:
            raise PermanentFetchError(
                f"cortex-docs-sync binary not on PATH ({self.binary!r}). "
                f"Install from "
                f"https://github.com/n0081183/cortex-docs-sync-v3"
            )

        output_dir = (self.output_root or log_path.parent) / "raw-sync-output"
        output_dir.mkdir(parents=True, exist_ok=True)
        argv = [
            self.binary, "sync",
            "--profile", str(opts.get("profile", "default")),
            "--base-url", source.base_url,
            "--output", str(output_dir),
            "--streaming",  # request line-protocol output
        ]
        progress = StreamingProgress()
        with open(log_path, "w", encoding="utf-8") as logf:
            logf.write(
                f"[cortex-docs-sync-v3:streaming] argv={argv!r}\n"
                f"[cortex-docs-sync-v3:streaming] timeout={self.timeout_s}s\n"
            )
            self._run_streaming(argv, logf, progress)
        return self._read_sync_output(output_dir)

    def _run_streaming(
        self, argv: list[str], logf, progress: StreamingProgress,
    ) -> None:
        """Spawn the binary; consume stdout line-by-line; emit progress."""
        deadline = time.monotonic() + self.timeout_s
        with subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        ) as proc:
            try:
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.rstrip("\n")
                    if time.monotonic() > deadline:
                        proc.kill()
                        raise TransientFetchError(
                            f"cortex-docs-sync-v3 streaming timed out "
                            f"after {self.timeout_s}s"
                        )
                    logf.write(line + "\n")
                    event = self._parse_event(line)
                    if event is None:
                        continue
                    self._apply_event(event, progress)
                    if self.progress_callback is not None:
                        try:
                            self.progress_callback(progress.to_dict())
                        except Exception:  # noqa: BLE001
                            log.exception(
                                "progress_callback raised; ignoring"
                            )
                rc = proc.wait(
                    timeout=max(0.0, deadline - time.monotonic()),
                )
            except subprocess.TimeoutExpired:
                proc.kill()
                raise TransientFetchError(
                    f"cortex-docs-sync-v3 wait() timed out"
                )
        # Classify exit code outside the with-block (proc is reaped).
        if rc != 0:
            if rc in (130, 137):
                raise TransientFetchError(
                    f"cortex-docs-sync-v3 killed (rc={rc})"
                )
            if rc in (3, 4):
                raise PermanentFetchError(
                    f"cortex-docs-sync-v3 hard failure (rc={rc})"
                )
            raise TransientFetchError(
                f"cortex-docs-sync-v3 returned {rc}"
            )

    @staticmethod
    def _parse_event(line: str) -> dict | None:
        """Return the JSON event dict or None if the line isn't an event."""
        stripped = line.strip()
        if not stripped or not stripped.startswith("{"):
            return None
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            return None
        if not isinstance(event, dict) or "event" not in event:
            return None
        return event

    @staticmethod
    def _apply_event(event: dict, progress: StreamingProgress) -> None:
        """Update cumulative progress from a single event."""
        kind = event.get("event")
        if kind == "start":
            progress.total = int(event.get("total", 0))
            progress.last_status = "started"
        elif kind == "document":
            pub_id = event.get("publication_id")
            status = event.get("status")
            progress.last_publication = pub_id
            progress.last_status = status
            if status == "fetched":
                progress.fetched += 1
            elif status == "failed":
                progress.failed += 1
                if pub_id and pub_id not in progress.failed_publications:
                    progress.failed_publications.append(pub_id)
            elif status == "retrying":
                progress.retried += 1
        elif kind == "done":
            progress.last_status = "done"
        # Unknown events: no state change; line already written to log.

    def _read_sync_output(self, output_dir: Path) -> list[FetchedDocument]:
        """Same contract as CortexDocsSyncFetcher: read sync_output.yaml."""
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
