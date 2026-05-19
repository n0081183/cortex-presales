"""Request-id contextvar."""
from __future__ import annotations

from contextvars import ContextVar

_request_id: ContextVar[str | None] = ContextVar("_cortex_request_id", default=None)


def current_request_id() -> str | None:
    return _request_id.get()


def bind_request_id(rid: str | None) -> None:
    _request_id.set(rid)
