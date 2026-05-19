"""Legacy import path — delegates to cortex_observability.

The canonical home for the offline gate is now
``cortex_observability.network_gate``. This module re-exports the
public surface for backward compatibility with code that imports
``cortex_api.middleware.network_gate`` directly. New code should
import from ``cortex_observability`` instead.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from cortex_observability.network_gate import (
    GatedTransport,
    OfflineModeViolation,
    is_online_permitted,
    online_window,
    _permitted,  # type: ignore[attr-defined]
)

if TYPE_CHECKING:
    from cortex_api.config import NetworkSection

__all__ = [
    "GatedTransport",
    "NetworkGateMiddleware",
    "OfflineModeViolation",
    "ONLINE_PREFIXES",
    "is_online_permitted",
    "online_window",
]


ONLINE_PREFIXES: dict[str, str] = {
    "/generate": "generate",
    "/sync":     "sync",
}


class NetworkGateMiddleware(BaseHTTPMiddleware):
    """Sets the online-permitted context flag for online-eligible
    request paths. The flag is read by
    :class:`cortex_observability.GatedTransport`."""

    def __init__(self, app, settings: "NetworkSection") -> None:  # noqa: ANN001
        super().__init__(app)
        self._allow_online = settings.allow_online
        self._allowed_modes = set(settings.allow_online_modes)

    async def dispatch(self, request: Request, call_next) -> Response:  # noqa: ANN001
        mode = next(
            (m for prefix, m in ONLINE_PREFIXES.items()
             if request.url.path.startswith(prefix)),
            None,
        )
        permitted = bool(
            self._allow_online and mode is not None
            and mode in self._allowed_modes
        )
        token = _permitted.set(permitted)
        try:
            return await call_next(request)
        finally:
            _permitted.reset(token)
