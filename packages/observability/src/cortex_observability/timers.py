"""Stage timing helpers — Phase 3+."""
from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def measure_ms() -> Iterator[list[int]]:
    """Capture wall-clock milliseconds for a code block.

    Usage:
        with measure_ms() as out:
            ...
        duration = out[0]
    """
    out: list[int] = [0]
    t0 = time.perf_counter()
    try:
        yield out
    finally:
        out[0] = int((time.perf_counter() - t0) * 1000)
