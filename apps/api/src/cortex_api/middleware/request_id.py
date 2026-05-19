"""Generate/propagate X-Request-ID and bind it to the logging contextvar."""
from __future__ import annotations

import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from cortex_observability.request_id import bind_request_id

_HEADER = "X-Request-ID"


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:  # noqa: ANN001
        rid = request.headers.get(_HEADER) or uuid.uuid4().hex
        bind_request_id(rid)
        try:
            response = await call_next(request)
        finally:
            bind_request_id(None)
        response.headers[_HEADER] = rid
        return response
