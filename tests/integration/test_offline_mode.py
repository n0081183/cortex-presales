"""Offline gate integration tests.

Originally a placeholder (Phase 2). Now backed by the canonical
:mod:`cortex_observability.network_gate` and the network-gate
middleware installed in :func:`cortex_web.api.build_app`.

We verify three things:

1. A :class:`GatedTransport` refuses outbound calls outside an
   :func:`online_window` and lets them through inside one.
2. The cortex-web middleware sets the gate's contextvar to False on
   /api/verify (the offline endpoint we care most about).
3. The cortex-web middleware opens the window on /api/generate (a
   path that may legitimately go online in a future LLM-based phase).
"""
from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from cortex_observability.network_gate import (
    GatedTransport,
    OfflineModeViolation,
    is_online_permitted,
    online_window,
)


def test_gated_transport_refuses_outbound_outside_window():
    """A bare HTTP request through GatedTransport raises
    OfflineModeViolation when no online_window is in effect."""
    client = httpx.Client(transport=GatedTransport())
    with pytest.raises(OfflineModeViolation):
        client.get("http://example.invalid/")


def test_gated_transport_permits_outbound_inside_window(monkeypatch):
    """Inside an online_window, the transport delegates to the real
    HTTPTransport. We can't talk to the real network in CI, so we
    monkeypatch the parent's handle_request to record the call."""
    seen: list[str] = []

    def fake_handle_request(self, request):
        seen.append(str(request.url))
        return httpx.Response(204)

    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", fake_handle_request,
    )
    client = httpx.Client(transport=GatedTransport())
    with online_window():
        r = client.get("http://example.invalid/")
    assert r.status_code == 204
    assert seen == ["http://example.invalid/"]
    # And the window closed cleanly:
    assert is_online_permitted() is False


@pytest.fixture
def fresh_app(tmp_path: Path):
    """Build a fresh cortex-web app instance (NOT yet started) so
    tests can add probe middleware before the app boots."""
    from cortex_sync.workspace import Workspace
    from cortex_web.api import build_app

    repo = Path(__file__).resolve().parents[2]
    ws = Workspace.at(tmp_path)
    return build_app(
        ws,
        ontology_path=repo / "corpus/ontology/cortex.yaml",
        aliases_path=repo / "corpus/aliases.yaml",
        manifest_schema_path=(
            repo / "packages/corpus/src/cortex_corpus/"
                   "schema/manifest.sql"
        ),
        audit_schema_path=(
            repo / "packages/audit/src/cortex_audit/"
                   "schema/audit.sql"
        ),
    )


def test_web_middleware_keeps_verify_offline_opens_for_generate(fresh_app):
    """The middleware in build_app should keep
    is_online_permitted() == False during offline endpoint handling
    and True during paths under /api/generate (the path on which a
    future LLM-grounded generate could legitimately go online).

    We attach two probe ROUTES (not middleware) — routes execute at
    the innermost layer, AFTER all middlewares have run, so they see
    the contextvar value that the gate middleware established.
    """
    from fastapi import APIRouter
    from fastapi.testclient import TestClient

    probes = APIRouter()

    @probes.get("/_probe/offline")
    async def _offline_probe() -> dict:
        # Path doesn't start with /api/generate or /sync → gate False
        return {"online": is_online_permitted()}

    @probes.get("/api/generate/_probe")
    async def _generate_probe() -> dict:
        # Path starts with /api/generate → gate True
        return {"online": is_online_permitted()}

    fresh_app.include_router(probes)

    with TestClient(fresh_app) as client:
        off = client.get("/_probe/offline").json()
        on = client.get("/api/generate/_probe").json()

    assert off == {"online": False}, (
        "non-generate, non-sync paths must NOT open the online window"
    )
    assert on == {"online": True}, (
        "/api/generate/* must open the online window"
    )
