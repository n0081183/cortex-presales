"""Sanitized config view (no secrets)."""
from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter(prefix="/config", tags=["config"])


@router.get("")
def get_config(request: Request) -> dict:
    s = request.app.state.settings
    return {
        "app": {
            "bind_host":          s.app.bind_host,
            "bind_port":          s.app.bind_port,
            "default_locale":     s.app.default_locale,
            "supported_locales":  s.app.supported_locales,
            "expose_docs":        s.app.expose_docs,
        },
        "network": {
            "allow_online":       s.network.allow_online,
            "allow_online_modes": s.network.allow_online_modes,
        },
        "retrieval":     s.retrieval.model_dump(),
        "verdict":       s.verdict.model_dump(),
        "generate": {
            "model":                     s.generate.model,
            "max_tokens":                s.generate.max_tokens,
            "require_post_verification": s.generate.require_post_verification,
            "timeout_seconds":           s.generate.timeout_seconds,
        },
        "sync": {
            "cortex_docs_rate_limit_rps": s.sync.cortex_docs_rate_limit_rps,
            "runpod_enabled":              s.sync.runpod_enabled,
        },
        "observability": s.observability.model_dump(),
    }
