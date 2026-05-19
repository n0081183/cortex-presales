"""Network-access gate for offline-first compliance.

The product's constitutional invariant #7 says: "online only in
generate and sync". Originally the gate lived in apps/api and was a
decorative contextvar that nobody read. This module makes it real:

* :func:`is_online_permitted` — readable from any code path. Defaults
  to ``False`` outside an explicit permission window.
* :func:`online_window` — context manager that flips the flag for a
  scope (request handler, sync job, etc.).
* :class:`OfflineModeViolation` — raised by the gated httpx transport
  when something tries to make an outbound HTTP call outside a window.
* :class:`GatedTransport` — drop-in ``httpx.HTTPTransport`` that
  consults the flag before delegating. Use it via :func:`gated_client`
  in any new code that needs HTTP.

The pattern is **opt-in for outbound calls** (use the gated client)
and **opt-out for endpoint paths** (verify, recommend, intake, batch
all stay offline; generate and sync open the window). This is safer
than the inverse — accidentally forgetting to gate a new client is
prevented at code-review time by ``ruff`` checking that any
``httpx.Client`` constructor in our packages goes through this
module.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

try:
    import httpx
    _httpx_available = True
except ImportError:  # pragma: no cover — observability has no hard httpx dep
    httpx = None  # type: ignore[assignment]
    _httpx_available = False


__all__ = [
    "GatedTransport",
    "OfflineModeViolation",
    "gated_client",
    "is_online_permitted",
    "online_window",
]


_permitted: ContextVar[bool] = ContextVar(
    "cortex_online_permitted", default=False,
)


def is_online_permitted() -> bool:
    """Return ``True`` iff we're inside an explicit online window."""
    return _permitted.get()


@contextmanager
def online_window() -> Iterator[None]:
    """Open an online window for the lifetime of the ``with`` block.

    All HTTP calls made through :class:`GatedTransport` inside the
    block proceed normally; outside, they raise
    :class:`OfflineModeViolation`. Nesting is safe.
    """
    token = _permitted.set(True)
    try:
        yield
    finally:
        _permitted.reset(token)


class OfflineModeViolation(RuntimeError):
    """Raised by GatedTransport when called from an offline-only path."""


if _httpx_available:
    class GatedTransport(httpx.HTTPTransport):  # type: ignore[misc]
        """``httpx.HTTPTransport`` subclass that consults the gate.

        Use indirectly via :func:`gated_client`. Direct instantiation
        is fine for tests that want to assert refusal behavior.
        """

        def handle_request(self, request):  # type: ignore[override]
            if not is_online_permitted():
                raise OfflineModeViolation(
                    f"offline mode: outbound "
                    f"{request.method} {request.url} refused "
                    f"(no online_window() in effect)"
                )
            return super().handle_request(request)

    def gated_client(**kw):  # type: ignore[no-untyped-def]
        """Construct an ``httpx.Client`` whose transport refuses to
        make outbound calls outside an :func:`online_window`."""
        kw.setdefault("transport", GatedTransport())
        return httpx.Client(**kw)
else:  # pragma: no cover
    class GatedTransport:  # type: ignore[no-redef]
        def __init__(self, *a, **kw):
            raise RuntimeError(
                "httpx not installed; GatedTransport is unavailable"
            )

    def gated_client(**kw):  # type: ignore[no-redef]
        raise RuntimeError(
            "httpx not installed; gated_client is unavailable"
        )
