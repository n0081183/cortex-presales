"""structlog configuration. JSON in production; console in dev."""
from __future__ import annotations

import logging
import sys
from typing import Any, Literal

import structlog

from cortex_observability.request_id import current_request_id

_SECRET_HINTS = ("api_key", "secret", "token", "password", "authorization")


def _inject_request_id(_l: Any, _m: str, d: dict[str, Any]) -> dict[str, Any]:
    rid = current_request_id()
    if rid:
        d.setdefault("request_id", rid)
    return d


def _scrub_secrets(_l: Any, _m: str, d: dict[str, Any]) -> dict[str, Any]:
    for k in list(d.keys()):
        if any(s in k.lower() for s in _SECRET_HINTS):
            d[k] = "***"
    return d


def configure_logging(
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO",
    fmt: Literal["json", "console"] = "json",
) -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=getattr(logging, level))
    procs: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _inject_request_id,
        _scrub_secrets,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    procs.append(
        structlog.processors.JSONRenderer()
        if fmt == "json"
        else structlog.dev.ConsoleRenderer(colors=True)
    )
    structlog.configure(
        processors=procs,
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level)),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
