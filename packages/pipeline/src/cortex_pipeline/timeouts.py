"""Wave C: per-stage timeouts.

Wraps the call to a pipeline stage with a real timeout via a
ThreadPoolExecutor — the stage runs in a worker thread; if it doesn't
complete within `seconds`, the wrapper raises `StageTimeout` and the
orchestrator surfaces an inconclusive(low_confidence) verdict with a
downgrade_reason of `stage_X_timeout`.

Why thread-pool, not asyncio
============================

A full asyncio refactor of the orchestrator + every stage is a
significant rewrite (each stage's signature changes; every call site
must `await`). For Wave C the goal is to bound stage wall-clock
without that refactor; threading gives us a real timeout (the future
is cancelled, the thread is left to finish as a daemon) at the cost
of not actually interrupting CPU-bound stages. That's acceptable —
our stages do IO (sqlite, in-memory index lookups) and the goal is
to fail-closed on pathological inputs, not preempt computation.

When asyncio is wanted later, this module is a one-call swap: replace
`with_timeout` with an `await asyncio.wait_for(...)` and the stages
become async. Per-stage timeouts live in `VerifyConfig` so the
surface area doesn't change.

Semantics
=========

`with_timeout(fn, *, timeout, stage_name)` runs `fn()` in a worker.
  - If `fn` returns within `timeout`, its return value is returned.
  - If `fn` raises, the exception propagates.
  - If `timeout` elapses first, `StageTimeout` is raised. The worker
    thread is *not* cancelled (Python doesn't allow that for threads).
    It runs to completion and its output is discarded.

`timeout=None` or `timeout<=0` disables the timeout — call is direct.
"""
from __future__ import annotations

from concurrent.futures import (
    ThreadPoolExecutor, TimeoutError as FutureTimeout,
)
from typing import Callable, TypeVar

T = TypeVar("T")


class StageTimeout(TimeoutError):
    """Raised when a stage exceeds its timeout budget.

    The pipeline orchestrator catches this and surfaces an
    inconclusive(low_confidence) verdict with a stage-tagged downgrade
    reason.
    """
    def __init__(self, stage_name: str, timeout: float):
        super().__init__(f"stage {stage_name!r} exceeded {timeout:.3f}s")
        self.stage_name = stage_name
        self.timeout = timeout


# Single shared pool keeps worker creation cheap.
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cortex-stage")


def with_timeout(
    fn: Callable[[], T], *,
    timeout: float | None,
    stage_name: str,
) -> T:
    """Run `fn` with a wall-clock timeout."""
    if timeout is None or timeout <= 0:
        return fn()
    fut = _POOL.submit(fn)
    try:
        return fut.result(timeout=timeout)
    except FutureTimeout:
        # Cancel only if not yet started; if running, it'll complete
        # in the background and we discard the result.
        fut.cancel()
        raise StageTimeout(stage_name, timeout) from None
