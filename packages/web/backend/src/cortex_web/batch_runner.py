"""In-process batch runner with progress tracking + event fan-out.

Two consumption modes coexist:
  * Polling via ``BatchRunner.get_progress(batch_id)`` (Wave M).
  * SSE via ``BatchRunner.subscribe(batch_id)`` (Wave O).

Polling stays for clients that can't do SSE and to keep the OpenAPI
schema describable (SSE streams are opaque to OpenAPI). The SSE
endpoint multiplexes the same internal state.

Subscriber API
--------------
``subscribe(batch_id) -> queue.Queue``
  Registers a subscriber and returns its event queue. Each event is
  a dict in one of these shapes:
    * ``{"type": "state", "state": "queued"|"running"|"completed"|"failed"}``
    * ``{"type": "progress", "completed": int, "total": int,
        "requirement_id": str}``
    * ``{"type": "row", "requirement_id": str}`` — emitted right
      after a row is persisted. The SSE handler hydrates the row by
      querying the BatchStore (keeps the worker thread cheap).
    * ``{"type": "done"}`` — terminal sentinel. After this, no more
      events for this batch_id.

If the batch is already terminal at subscribe time, the queue is
pre-seeded with the final state + done events so the caller can
exit cleanly without hanging.

Thread-safety
-------------
``_records`` and ``_subscribers`` are guarded by a single lock.
``queue.Queue.put_nowait`` is itself thread-safe; the async reader
side uses ``loop.run_in_executor(None, q.get, timeout)`` so the
event loop never blocks.

Slow subscriber handling
------------------------
Queues are bounded (``SUBSCRIBER_QUEUE_DEPTH``). On overflow we DROP
the event and log a warning — never block the publisher. Progress
counters are monotonic so a missed tick just makes the next tick
visibly larger. The terminal ``done`` event is also a best-effort
publish; if dropped, the SSE handler's own ``get(timeout=...)`` loop
detects state via a periodic re-poll.
"""
from __future__ import annotations

import logging
import queue
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from cortex_intake.batch import run_batch as _run_batch_sync
from cortex_intake.persistence import BatchStore
from cortex_pipeline.orchestrator import VerifyEngine


log = logging.getLogger(__name__)

SUBSCRIBER_QUEUE_DEPTH = 256


@dataclass
class _BatchProgress:
    batch_id: str
    state: str = "queued"
    total: int = 0
    completed: int = 0
    failed: int = 0
    started_at: str | None = None
    finished_at: str | None = None
    error_msg: str | None = None


class BatchRunner:
    """Drives batch verify in a background thread + fans out events."""

    def __init__(
        self,
        store_path: Path,
        get_engine: Callable[[], VerifyEngine],
    ):
        self.store_path = Path(store_path)
        self.get_engine = get_engine
        self._records: dict[str, _BatchProgress] = {}
        self._subscribers: dict[str, list[queue.Queue]] = {}
        self._lock = threading.Lock()

    # ── lifecycle ──────────────────────────────────────────────

    def start(
        self,
        batch_id: str,
        total: int,
        default_product_scope: list[str],
    ) -> None:
        record = _BatchProgress(
            batch_id=batch_id, state="queued", total=total,
        )
        with self._lock:
            self._records[batch_id] = record
        threading.Thread(
            target=self._worker,
            name=f"batch-{batch_id[:8]}",
            args=(batch_id, default_product_scope),
            daemon=True,
        ).start()

    def get_progress(self, batch_id: str) -> _BatchProgress | None:
        with self._lock:
            return self._records.get(batch_id)

    # ── subscription ───────────────────────────────────────────

    def subscribe(self, batch_id: str) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=SUBSCRIBER_QUEUE_DEPTH)
        with self._lock:
            self._subscribers.setdefault(batch_id, []).append(q)
            record = self._records.get(batch_id)
        if record is not None and record.state in ("completed", "failed"):
            try:
                q.put_nowait({"type": "state", "state": record.state})
                q.put_nowait({"type": "done"})
            except queue.Full:
                pass
        return q

    def unsubscribe(self, batch_id: str, q: queue.Queue) -> None:
        """Safe to call multiple times — idempotent."""
        with self._lock:
            subs = self._subscribers.get(batch_id)
            if subs and q in subs:
                subs.remove(q)
            if subs is not None and not subs:
                self._subscribers.pop(batch_id, None)

    def _publish(self, batch_id: str, event: dict[str, Any]) -> None:
        """Best-effort fan-out. Drops events for full queues."""
        with self._lock:
            subs = list(self._subscribers.get(batch_id, []))
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                log.warning(
                    "dropping SSE event for slow subscriber on %s",
                    batch_id,
                )

    # ── worker ─────────────────────────────────────────────────

    def _worker(
        self, batch_id: str, default_product_scope: list[str],
    ) -> None:
        record = self._records[batch_id]
        record.state = "running"
        record.started_at = _utc_iso()
        self._publish(batch_id, {"type": "state", "state": "running"})

        def progress_cb(i: int, total: int, requirement_id: str):
            record.completed = i
            record.total = total
            self._publish(batch_id, {
                "type": "progress",
                "completed": i, "total": total,
                "requirement_id": requirement_id,
            })
            self._publish(batch_id, {
                "type": "row",
                "requirement_id": requirement_id,
            })

        store = BatchStore.open(self.store_path)
        try:
            engine = self.get_engine()
            _run_batch_sync(
                store, batch_id, engine,
                default_product_scope=default_product_scope,
                progress=progress_cb,
                on_error_continue=True,
            )
            record.state = "completed"
            record.finished_at = _utc_iso()
        except Exception as exc:  # noqa: BLE001
            log.exception("batch %s failed", batch_id)
            record.state = "failed"
            record.error_msg = repr(exc)
            record.finished_at = _utc_iso()
        finally:
            try:
                store._conn.close()  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass
        self._publish(batch_id, {"type": "state", "state": record.state})
        self._publish(batch_id, {"type": "done"})


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_batch_id() -> str:
    return "batch_" + uuid.uuid4().hex[:16]
