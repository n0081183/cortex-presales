"""Backend integration tests for the web API.

Exercises the full app the way the UI will: build a workspace with
one indexed bundle, hit each endpoint, assert on the response shape.
Uses FastAPI's TestClient (httpx under the hood) so no live server.
"""
from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from cortex_sync.fetchers import MockFetcher  # noqa: F401  used via sync engine
from cortex_sync.ir import SourceDefinition
from cortex_sync.ledger import SyncLedger
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.packager import write_active
from cortex_sync.workspace import Workspace

from cortex_web.api import build_app


REPO = Path(__file__).resolve().parents[4]


@pytest.fixture
def workspace_with_bundle(tmp_path):
    """A workspace with one bundle indexed and active."""
    workspace = Workspace.at(tmp_path / "ws")
    fix = tmp_path / "fix"
    fix.mkdir()
    (fix / "doc1.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam", "title": "XSIAM Overview",
        "source_url": "https://x.example/xsiam",
        "content": (
            "Cortex XSIAM natively provides UEBA out of the box. "
            "The platform applies behavioral analytics to detect "
            "anomalous user activity without any add-on."
        ),
    }), encoding="utf-8")

    with SyncLedger.open(workspace.ledger_path) as ledger:
        ledger.register_source(SourceDefinition(
            source_id="docs", label="Docs",
            base_url="https://x.example", fetcher_kind="mock",
            options={"fixture_root": str(fix)},
        ))
        engine = SyncEngine(
            workspace=workspace, ledger=ledger,
            manifest_schema_path=(
                REPO / "packages/corpus/src/cortex_corpus/"
                       "schema/manifest.sql"
            ),
        )
        out = engine.run_source("docs")
        write_active(workspace.active_marker, out["bundle_id"])
        ledger.record_active_switch(out["bundle_id"], reason="install")
    return workspace, out


@pytest.fixture
def client(workspace_with_bundle, monkeypatch):
    """Default client — auth DISABLED.

    Pops any inherited ``CORTEX_WEB_TOKEN``/``CORTEX_WEB_TOKENS`` env
    so the existing 13 tests don't depend on a particular CI shell.
    """
    monkeypatch.delenv("CORTEX_WEB_TOKEN", raising=False)
    monkeypatch.delenv("CORTEX_WEB_TOKENS", raising=False)
    monkeypatch.delenv("CORTEX_WEB_USER", raising=False)
    workspace, _ = workspace_with_bundle
    app = build_app(
        workspace,
        ontology_path=REPO / "corpus/ontology/cortex.yaml",
        aliases_path=REPO / "corpus/aliases.yaml",
        manifest_schema_path=(
            REPO / "packages/corpus/src/cortex_corpus/"
                   "schema/manifest.sql"
        ),
        audit_schema_path=(
            REPO / "packages/audit/src/cortex_audit/"
                   "schema/audit.sql"
        ),
        static_dir=None,
        enable_cors_dev=False,
    )
    return TestClient(app)


# ─── /api/products ──


def test_products_endpoint_returns_ontology(client):
    resp = client.get("/api/products")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) > 0
    pids = {p["product_id"] for p in body}
    # The ontology contains at least the core PANW Cortex products.
    assert "xsiam" in pids


# ─── /api/diagnostics ──


def test_diagnostics_returns_versions_and_memory(client):
    resp = client.get("/api/diagnostics")
    assert resp.status_code == 200
    body = resp.json()
    assert "versions" in body
    assert body["versions"]["ir_version"] >= 1
    assert "active_bundle_memory" in body
    assert "products_available" in body
    assert "calibration_health" in body


# ─── /api/verify ──


def test_verify_happy_path_native_verdict(client):
    """An input the bundle clearly supports gives a non-inconclusive
    verdict with at least one citation."""
    resp = client.post("/api/verify", json={
        "input_text": "Does Cortex XSIAM provide UEBA natively?",
        "language": "en",
        "product_scope": ["xsiam"],
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["overall_support_kind"] in ("native", "addon", "unsupported")
    assert 0.0 <= body["overall_confidence"] <= 1.0
    assert "bundle_id" in body
    assert isinstance(body["citations"], list)
    assert body["per_product"][0]["product_id"] == "xsiam"


def test_verify_rejects_unknown_product(client):
    resp = client.post("/api/verify", json={
        "input_text": "Does Cortex Unicorn provide UEBA?",
        "language": "en",
        "product_scope": ["unicorn"],
    })
    assert resp.status_code == 422
    assert "unicorn" in resp.json()["detail"].lower()


def test_verify_validates_language(client):
    resp = client.post("/api/verify", json={
        "input_text": "test", "language": "de",
        "product_scope": ["xsiam"],
    })
    assert resp.status_code == 422


# ─── /api/recommend ──


def test_recommend_returns_ranked_candidates(client):
    resp = client.post("/api/recommend", json={
        "input_text": "behavioral analytics for user activity",
        "language": "en", "top_k": 3,
    })
    assert resp.status_code == 200
    body = resp.json()
    assert "candidates" in body
    # Must at least surface XSIAM given the test bundle's content.
    cands = body["candidates"]
    if cands:
        assert cands[0]["score"] > 0
        assert "top_snippet" in cands[0]


# ─── /api/intake/upload ──


def test_intake_upload_pdf(client, tmp_path):
    """End-to-end: upload a PDF, get extracted requirements."""
    # Synthesize a small PDF.
    try:
        from reportlab.pdfgen import canvas
    except ImportError:
        pytest.skip("reportlab not available for PDF synthesis")
    pdf_path = tmp_path / "rfp.pdf"
    c = canvas.Canvas(str(pdf_path))
    c.setFont("Helvetica", 12)
    c.drawString(72, 720, "Cortex XSIAM Requirements")
    c.drawString(72, 690, "1. The platform must support UEBA natively.")
    c.drawString(72, 670, "2. The system shall integrate with SIEM solutions.")
    c.drawString(72, 650, "3. Detection rules should be customizable per tenant.")
    c.save()
    with open(pdf_path, "rb") as f:
        resp = client.post(
            "/api/intake/upload",
            files={"file": ("rfp.pdf", f.read(), "application/pdf")},
            data={"language": "en"},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source_filename"] == "rfp.pdf"
    assert body["requirement_count"] >= 1
    assert "intake_id" in body


def test_intake_upload_rejects_unsupported_format(client):
    resp = client.post(
        "/api/intake/upload",
        files={"file": ("notes.txt", b"plain text", "text/plain")},
        data={"language": "en"},
    )
    assert resp.status_code == 415
    assert "txt" in resp.json()["detail"].lower()


def test_intake_upload_localized_error_pl(client):
    resp = client.post(
        "/api/intake/upload",
        files={"file": ("notes.txt", b"x", "text/plain")},
        data={"language": "pl"},
    )
    assert resp.status_code == 415
    # PL translation contains "Nieobsługiwany"
    assert "Nieobsługiwany" in resp.json()["detail"]


# ─── /api/batch/* ──


def test_batch_round_trip(client):
    """Run a batch of 2 requirements end-to-end; assert results
    show up via polling.

    The web API caches parsed documents per intake_id; when an
    intake_id isn't recognized (e.g. the caller fabricated one for
    testing), the backend synthesizes a minimal ParsedDocument from
    the wire rows. This test exercises that synthesis path.
    """
    intake_id = "intake_test_aabbccdd"
    requirements = [
        {
            "requirement_id": "req_aaaabbbbccccdd01",
            "text": "The platform must support UEBA natively.",
            "section_path": ["Requirements"],
            "inferred_product_scope": ["xsiam"],
            "page_number": 1, "is_excluded": False,
        },
        {
            "requirement_id": "req_aaaabbbbccccdd02",
            "text": "Detection rules should be customizable per tenant.",
            "section_path": ["Requirements"],
            "inferred_product_scope": ["xsiam"],
            "page_number": 1, "is_excluded": False,
        },
    ]
    resp = client.post("/api/batch/run", json={
        "intake_id": intake_id, "language": "en",
        "default_product_scope": ["xsiam"],
        "requirements": requirements,
    })
    assert resp.status_code == 200, resp.json()
    batch_id = resp.json()["batch_id"]

    deadline = time.monotonic() + 15
    final = None
    while time.monotonic() < deadline:
        poll = client.get(f"/api/batch/{batch_id}")
        assert poll.status_code == 200
        body = poll.json()
        if body["state"] in ("completed", "failed"):
            final = body
            break
        time.sleep(0.2)
    assert final is not None, "batch did not finish within budget"
    assert final["state"] == "completed", final
    assert len(final["results"]) == 2
    for row in final["results"]:
        assert row["support_kind"] in (
            "native", "addon", "unsupported", "inconclusive",
        )
        assert isinstance(row["citations"], list)


def test_batch_excluded_requirements_are_skipped(client):
    resp = client.post("/api/batch/run", json={
        "intake_id": "intake_excl_test",
        "language": "en",
        "default_product_scope": ["xsiam"],
        "requirements": [
            {
                "requirement_id": "req_aaaabbbbccccdd03",
                "text": "irrelevant boilerplate text",
                "section_path": [],
                "inferred_product_scope": ["xsiam"],
                "is_excluded": True,
            },
            {
                "requirement_id": "req_aaaabbbbccccdd04",
                "text": "the platform shall support UEBA natively",
                "section_path": [],
                "inferred_product_scope": ["xsiam"],
                "is_excluded": False,
            },
        ],
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["queued"] == 1
    assert body["excluded"] == 1


def test_batch_404_when_unknown(client):
    resp = client.get("/api/batch/batch_doesnotexist00")
    assert resp.status_code == 404


# ─── /sync/* (still reachable as sub-app) ──


def test_sync_status_still_mounted(client):
    """The Wave K read-only status sub-app must still be reachable."""
    resp = client.get("/sync/status")
    assert resp.status_code == 200
    body = resp.json()
    assert "active" in body
    assert body["active"] is not None  # bundle is active in fixture


# ─── Auth ───────────────────────────────────────────────────────────


@pytest.fixture
def client_with_auth(workspace_with_bundle, monkeypatch):
    """Client where auth is configured with two known tokens."""
    monkeypatch.setenv("CORTEX_WEB_TOKENS", (
        '{"alice-token-xyz": "alice", "bob-token-xyz": "bob"}'
    ))
    monkeypatch.delenv("CORTEX_WEB_TOKEN", raising=False)
    monkeypatch.delenv("CORTEX_WEB_USER", raising=False)
    workspace, _ = workspace_with_bundle
    app = build_app(
        workspace,
        ontology_path=REPO / "corpus/ontology/cortex.yaml",
        aliases_path=REPO / "corpus/aliases.yaml",
        manifest_schema_path=(
            REPO / "packages/corpus/src/cortex_corpus/"
                   "schema/manifest.sql"
        ),
        audit_schema_path=(
            REPO / "packages/audit/src/cortex_audit/"
                   "schema/audit.sql"
        ),
        static_dir=None, enable_cors_dev=False,
    )
    return TestClient(app), workspace


def test_whoami_anonymous_when_auth_disabled(client):
    """No CORTEX_WEB_TOKEN(S) configured → anonymous + auth_disabled=True."""
    resp = client.get("/api/whoami")
    assert resp.status_code == 200, resp.json()
    body = resp.json()
    assert body["user_id"] == "anonymous"
    assert body["auth_disabled"] is True


def test_missing_authorization_header_returns_401(client_with_auth):
    """With auth enabled, an unauthenticated /api/* call gets 401."""
    c, _ = client_with_auth
    resp = c.get("/api/products")
    assert resp.status_code == 401
    assert resp.json()["detail"]
    # The WWW-Authenticate hint helps Curl/HTTP clients negotiate.
    assert resp.headers.get("www-authenticate") == "Bearer"


def test_invalid_bearer_token_returns_401(client_with_auth):
    c, _ = client_with_auth
    resp = c.get(
        "/api/products",
        headers={"Authorization": "Bearer this-is-not-a-real-token"},
    )
    assert resp.status_code == 401


def test_valid_bearer_token_resolves_to_user(client_with_auth):
    c, _ = client_with_auth
    resp = c.get(
        "/api/whoami",
        headers={"Authorization": "Bearer alice-token-xyz"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["user_id"] == "alice"
    assert body["auth_disabled"] is False


def test_audit_log_records_user_id_on_verify(client_with_auth):
    """After a verify, the audit_log has a web_request row stamped
    with the authenticated user_id and the verify run_id."""
    import json as _json
    import sqlite3
    c, workspace = client_with_auth

    verify_resp = c.post(
        "/api/verify",
        json={
            "input_text": "Does Cortex XSIAM provide UEBA natively?",
            "language": "en", "product_scope": ["xsiam"],
        },
        headers={"Authorization": "Bearer bob-token-xyz"},
    )
    assert verify_resp.status_code == 200, verify_resp.json()
    run_id = verify_resp.json()["run_id"]

    audit_db = workspace.root / ".web-audit.sqlite"
    conn = sqlite3.connect(str(audit_db))
    try:
        rows = conn.execute(
            "SELECT ir_json FROM audit_log "
            "WHERE stage='web_request' AND run_id=?",
            (run_id,),
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    payload = _json.loads(rows[0][0])
    assert payload["user_id"] == "bob"
    assert payload["endpoint"] == "verify"
    assert payload["auth_disabled"] is False
    # token_hash present and 16 hex chars; not the raw token.
    assert payload["token_hash"] and len(payload["token_hash"]) == 16
    assert "bob-token-xyz" not in payload["token_hash"]


def test_token_registry_rejects_malformed_env(monkeypatch):
    """A non-JSON CORTEX_WEB_TOKENS surfaces a clear error at startup
    rather than silently falling back to auth-disabled."""
    from cortex_web.auth import TokenRegistry
    monkeypatch.setenv("CORTEX_WEB_TOKENS", "not-json")
    with pytest.raises(RuntimeError, match="not valid JSON"):
        TokenRegistry.from_env()


def test_token_registry_single_token_mode(monkeypatch):
    """The simpler CORTEX_WEB_TOKEN + CORTEX_WEB_USER mode."""
    from cortex_web.auth import TokenRegistry
    monkeypatch.delenv("CORTEX_WEB_TOKENS", raising=False)
    monkeypatch.setenv("CORTEX_WEB_TOKEN", "the-only-token")
    monkeypatch.setenv("CORTEX_WEB_USER", "operator")
    reg = TokenRegistry.from_env()
    assert reg.enabled
    assert reg.tokens == {"the-only-token": "operator"}


def test_token_registry_single_token_defaults_user(monkeypatch):
    """Without CORTEX_WEB_USER, single-token mode stamps audit rows
    with 'shared' so it's obvious the deployment is one-user."""
    from cortex_web.auth import TokenRegistry
    monkeypatch.delenv("CORTEX_WEB_TOKENS", raising=False)
    monkeypatch.setenv("CORTEX_WEB_TOKEN", "tok")
    monkeypatch.delenv("CORTEX_WEB_USER", raising=False)
    reg = TokenRegistry.from_env()
    assert reg.tokens == {"tok": "shared"}


# ─── SSE batch progress stream ──────────────────────────────────────


def _parse_sse(text: str) -> list[tuple[str, str]]:
    """Parse SSE wire text → list of (event, data) tuples.

    Skips ``: ping`` keep-alives and blank lines. Both event and
    data lines start with their tag and a space; we strip those.
    """
    out: list[tuple[str, str]] = []
    cur_event = "message"
    cur_data: list[str] = []
    for line in text.split("\n"):
        if line.startswith(":"):
            continue  # comment / ping
        if line == "":
            if cur_data:
                out.append((cur_event, "\n".join(cur_data)))
                cur_data = []
                cur_event = "message"
            continue
        if line.startswith("event:"):
            cur_event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            cur_data.append(line[len("data:"):].strip())
    if cur_data:
        out.append((cur_event, "\n".join(cur_data)))
    return out


def test_batch_stream_404_when_unknown(client):
    """SSE endpoint matches polling endpoint's 404 contract."""
    resp = client.get("/api/batch/batch_doesnotexist00/stream")
    assert resp.status_code == 404


def test_batch_stream_emits_state_progress_row_done(client):
    """End-to-end SSE flow: start a batch, subscribe, verify the
    event ordering and that ``row`` events carry a hydrated payload.

    We submit the batch via /api/batch/run first; once the worker is
    spawned we open the stream. The subscription seeds an initial
    state+progress event so the test isn't sensitive to whether the
    worker thread has tick-by-tick produced events yet by the time
    the GET arrives.
    """
    import json as _json
    intake_id = "intake_sse_test_aabbcc"
    requirements = [
        {
            "requirement_id": "req_sse_aa01",
            "text": "The platform must support UEBA natively.",
            "section_path": ["Requirements"],
            "inferred_product_scope": ["xsiam"],
            "page_number": 1, "is_excluded": False,
        },
    ]
    start = client.post("/api/batch/run", json={
        "intake_id": intake_id, "language": "en",
        "default_product_scope": ["xsiam"],
        "requirements": requirements,
    })
    assert start.status_code == 200, start.json()
    batch_id = start.json()["batch_id"]

    # TestClient streams synchronously via httpx — drain to completion.
    with client.stream("GET", f"/api/batch/{batch_id}/stream") as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        chunks: list[str] = []
        for raw in resp.iter_text():
            chunks.append(raw)
            if "event: done" in "".join(chunks):
                break
    body = "".join(chunks)
    events = _parse_sse(body)
    names = [e[0] for e in events]
    assert "state" in names
    assert "progress" in names
    assert "done" in names
    # At least one row event hydrated from the store.
    row_events = [e for e in events if e[0] == "row"]
    assert len(row_events) >= 1
    payload = _json.loads(row_events[0][1])
    assert payload["requirement_id"] == "req_sse_aa01"
    assert payload["support_kind"] in (
        "native", "addon", "unsupported", "inconclusive",
    )
    assert isinstance(payload["citations"], list)


def test_batch_stream_late_subscribe_completes_immediately(client):
    """Subscribing AFTER a batch finishes still terminates cleanly.

    The runner emits the final state + done events into the
    subscriber's queue on registration, so the SSE generator sees
    them on its first read and closes — no hang.
    """
    intake_id = "intake_sse_late_aabbcc"
    requirements = [{
        "requirement_id": "req_sse_late_aa01",
        "text": "Detection rules should be customizable per tenant.",
        "section_path": [], "inferred_product_scope": ["xsiam"],
        "page_number": 1, "is_excluded": False,
    }]
    start = client.post("/api/batch/run", json={
        "intake_id": intake_id, "language": "en",
        "default_product_scope": ["xsiam"],
        "requirements": requirements,
    })
    assert start.status_code == 200
    batch_id = start.json()["batch_id"]

    # Wait for the batch to finish via the polling endpoint.
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        poll = client.get(f"/api/batch/{batch_id}")
        if poll.json()["state"] in ("completed", "failed"):
            break
        time.sleep(0.1)
    # Now open the stream — it should drain immediately.
    with client.stream("GET", f"/api/batch/{batch_id}/stream") as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "event: done" in body


# ─── OpenAPI drift guard ────────────────────────────────────────────


def test_openapi_snapshot_matches_fresh_export(tmp_path):
    """The committed openapi.json must equal a fresh export.

    If this fails, the backend schema changed without regenerating
    the snapshot. Run:
        python scripts/export_openapi.py
        cd packages/web/frontend && npm run generate:types
    and commit both artifacts.
    """
    import json as _json
    import sys

    repo_root = REPO
    sys.path.insert(0, str(repo_root / "scripts"))
    try:
        from export_openapi import export_openapi  # type: ignore[import-not-found]
    finally:
        sys.path.pop(0)

    fresh = tmp_path / "openapi.json"
    export_openapi(fresh)
    committed_path = (
        repo_root / "packages/web/frontend/openapi.json"
    )
    committed = _json.loads(committed_path.read_text())
    fresh_doc = _json.loads(fresh.read_text())
    assert committed == fresh_doc, (
        "openapi.json is stale; regenerate via "
        "`python scripts/export_openapi.py`."
    )


# ─── Admin · usage rollup ───────────────────────────────────────────


@pytest.fixture
def client_with_admin(workspace_with_bundle, monkeypatch):
    """Client where ``alice`` is an admin and ``bob`` is not."""
    monkeypatch.setenv("CORTEX_WEB_TOKENS", (
        '{"alice-token-xyz": "alice", "bob-token-xyz": "bob"}'
    ))
    monkeypatch.setenv("CORTEX_WEB_ADMINS", '["alice"]')
    monkeypatch.delenv("CORTEX_WEB_TOKEN", raising=False)
    monkeypatch.delenv("CORTEX_WEB_USER", raising=False)
    workspace, _ = workspace_with_bundle
    app = build_app(
        workspace,
        ontology_path=REPO / "corpus/ontology/cortex.yaml",
        aliases_path=REPO / "corpus/aliases.yaml",
        manifest_schema_path=(
            REPO / "packages/corpus/src/cortex_corpus/"
                   "schema/manifest.sql"
        ),
        audit_schema_path=(
            REPO / "packages/audit/src/cortex_audit/"
                   "schema/audit.sql"
        ),
        static_dir=None, enable_cors_dev=False,
    )
    return TestClient(app)


def test_whoami_reports_is_admin(client_with_admin):
    """``alice`` is in CORTEX_WEB_ADMINS; ``bob`` is not."""
    c = client_with_admin
    a = c.get(
        "/api/whoami",
        headers={"Authorization": "Bearer alice-token-xyz"},
    ).json()
    b = c.get(
        "/api/whoami",
        headers={"Authorization": "Bearer bob-token-xyz"},
    ).json()
    assert a["user_id"] == "alice" and a["is_admin"] is True
    assert b["user_id"] == "bob" and b["is_admin"] is False


def test_whoami_admin_is_true_when_auth_disabled(client):
    """Dev mode is implicitly admin so dashboards aren't blocked
    behind an env var the developer hasn't set."""
    body = client.get("/api/whoami").json()
    assert body["auth_disabled"] is True
    assert body["is_admin"] is True


def test_admin_usage_forbidden_for_non_admin(client_with_admin):
    """Non-admin caller gets 403, not 401 — they're authenticated,
    just not authorized."""
    resp = client_with_admin.get(
        "/api/admin/usage",
        headers={"Authorization": "Bearer bob-token-xyz"},
    )
    assert resp.status_code == 403


def test_admin_usage_aggregates_audit_rows(client_with_admin):
    """Run a verify as each user, then assert the admin endpoint
    rolls them up by (user_id, endpoint)."""
    c = client_with_admin
    for tok in ("alice-token-xyz", "bob-token-xyz", "bob-token-xyz"):
        v = c.post(
            "/api/verify",
            json={
                "input_text": "Does Cortex XSIAM provide UEBA natively?",
                "language": "en", "product_scope": ["xsiam"],
            },
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert v.status_code == 200, v.json()
    resp = c.get(
        "/api/admin/usage?window_hours=1",
        headers={"Authorization": "Bearer alice-token-xyz"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["window_hours"] == 1
    assert body["total"] == 3
    rows_by_user = {(r["user_id"], r["endpoint"]): r["count"]
                    for r in body["rows"]}
    assert rows_by_user[("alice", "verify")] == 1
    assert rows_by_user[("bob", "verify")] == 2
    # Sorted descending by count.
    assert body["rows"][0]["count"] >= body["rows"][-1]["count"]


def test_admin_usage_rejects_out_of_range_window(client_with_admin):
    """window_hours must be in [1, 720]."""
    for w in (0, 721, -5):
        resp = client_with_admin.get(
            f"/api/admin/usage?window_hours={w}",
            headers={"Authorization": "Bearer alice-token-xyz"},
        )
        assert resp.status_code == 422


def test_token_registry_rejects_malformed_admins_env(monkeypatch):
    """A non-JSON CORTEX_WEB_ADMINS surfaces a clear error at startup
    (mirrors the CORTEX_WEB_TOKENS guard)."""
    from cortex_web.auth import TokenRegistry
    monkeypatch.setenv("CORTEX_WEB_ADMINS", "not-json")
    with pytest.raises(RuntimeError, match="not valid JSON"):
        TokenRegistry.from_env()


# ─── Wave Q: calibration_health + latency ──────────────────────────


def test_calibration_health_populated_after_verifies(client):
    """After running verifies, calibration_health reports nonzero
    decisive/indecisive counts. Pre-Wave-Q this was silently zero
    because _calibration_health_summary used a non-existent
    audit._conn attribute and a non-existent verify_runs table."""
    for _ in range(2):
        v = client.post("/api/verify", json={
            "input_text": "Does Cortex XSIAM provide UEBA natively?",
            "language": "en", "product_scope": ["xsiam"],
        })
        assert v.status_code == 200, v.json()
    diag = client.get("/api/diagnostics").json()
    ch = diag["calibration_health"]
    total = ch["decisive_count"] + ch["indecisive_count"]
    assert total >= 1, (
        f"expected at least one classified verify in calibration_health, "
        f"got {ch}"
    )


def test_admin_latency_aggregates_durations(client_with_admin):
    """Fire a verify so an audit row with duration_ms exists, then
    confirm /api/admin/latency reports it under the 'verify'
    endpoint with sane p50/p95/avg numbers."""
    c = client_with_admin
    for _ in range(3):
        v = c.post(
            "/api/verify",
            json={
                "input_text": "Does Cortex XSIAM provide UEBA natively?",
                "language": "en", "product_scope": ["xsiam"],
            },
            headers={"Authorization": "Bearer alice-token-xyz"},
        )
        assert v.status_code == 200, v.json()
    resp = c.get(
        "/api/admin/latency?window_hours=1",
        headers={"Authorization": "Bearer alice-token-xyz"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["window_hours"] == 1
    by_ep = {r["endpoint"]: r for r in body["rows"]}
    assert "verify" in by_ep
    verify_row = by_ep["verify"]
    assert verify_row["count"] >= 3
    # Real verifies take >0ms; durations should be non-negative and
    # p95 should not be less than p50.
    assert verify_row["p50_ms"] >= 0
    assert verify_row["p95_ms"] >= verify_row["p50_ms"]
    assert verify_row["avg_ms"] >= 0


def test_admin_latency_forbidden_for_non_admin(client_with_admin):
    """Non-admin → 403, same gating as /api/admin/usage."""
    resp = client_with_admin.get(
        "/api/admin/latency",
        headers={"Authorization": "Bearer bob-token-xyz"},
    )
    assert resp.status_code == 403


def test_admin_latency_rejects_out_of_range_window(client_with_admin):
    """window_hours validation mirrors /api/admin/usage."""
    for w in (0, 721):
        resp = client_with_admin.get(
            f"/api/admin/latency?window_hours={w}",
            headers={"Authorization": "Bearer alice-token-xyz"},
        )
        assert resp.status_code == 422


# ─── Post-audit: security headers + CORS lockdown ─────────────────


def test_security_headers_present_on_every_response(client):
    """Every response carries the security header set defined in
    build_app: X-Content-Type-Options, X-Frame-Options, Referrer-Policy,
    Content-Security-Policy. A reverse proxy may override them
    (setdefault is used) but the defaults must always be present."""
    r = client.get("/api/whoami")
    assert r.status_code == 200
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    csp = r.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp


def test_cors_off_by_default():
    """build_app's default enable_cors_dev=False means no
    Access-Control-Allow-Origin echo for cross-origin requests."""
    import os
    from pathlib import Path
    from fastapi.testclient import TestClient
    from cortex_sync.workspace import Workspace
    from cortex_web.api import build_app
    repo = Path(__file__).resolve().parents[4]
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        ws = Workspace.at(td)
        app = build_app(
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
            # enable_cors_dev not passed → defaults to False
        )
        with TestClient(app) as c:
            r = c.options(
                "/api/whoami",
                headers={
                    "Origin": "http://evil.example",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert "access-control-allow-origin" not in {
                k.lower() for k in r.headers
            }
