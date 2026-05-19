"""Tests for the notifications module.

Uses the same threaded-HTTPServer pattern as test_runpod_api: a tiny
HTTP server records every webhook POST so the test can assert on
payload shape, count, dedup behavior, and slow-webhook isolation.
"""
from __future__ import annotations

import io
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

from cortex_sync.ledger import SyncLedger
from cortex_sync.notify import (
    NotifyConfig, Notifier, WebhookConfig, _is_duplicate, _mark_sent,
    _payload_sync_run_failed, _payload_diff_semantic_threshold,
    _payload_bundle_incompatible, load_notify_config,
    sweep_pending_notifications,
)
from cortex_sync.workspace import Workspace


# ─── Mock webhook receiver ────────────────────────────────────────


class _RecordingHandler(BaseHTTPRequestHandler):
    """Records the body of every POST + responds 200."""

    def log_message(self, *args, **kwargs):
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        auth = self.headers.get("Authorization")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"_raw": body.decode("utf-8", errors="replace")}
        # Honor configured slow-response on the path "/slow".
        if self.path == "/slow":
            time.sleep(self.server.slow_delay_s)  # type: ignore[attr-defined]
        # Honor configured failing path.
        if self.path == "/fail":
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            self.server.recorded.append({  # type: ignore[attr-defined]
                "path": self.path, "auth": auth, "payload": parsed,
            })
            return
        self.server.recorded.append({  # type: ignore[attr-defined]
            "path": self.path, "auth": auth, "payload": parsed,
        })
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


def _find_free_port() -> int:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _RecorderServer:
    def __init__(self, slow_delay_s: float = 0.0):
        self.port = _find_free_port()
        self.slow_delay_s = slow_delay_s
        self.server: HTTPServer | None = None
        self.thread: threading.Thread | None = None

    def __enter__(self):
        self.server = HTTPServer(
            ("127.0.0.1", self.port), _RecordingHandler,
        )
        self.server.recorded = []  # type: ignore[attr-defined]
        self.server.slow_delay_s = self.slow_delay_s  # type: ignore[attr-defined]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True,
        )
        self.thread.start()
        return self

    def __exit__(self, *exc):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=2)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def recorded(self) -> list:
        return self.server.recorded  # type: ignore[attr-defined,union-attr]


# ─── Fixtures ─────────────────────────────────────────────────────


@pytest.fixture
def workspace(tmp_path):
    return Workspace.at(tmp_path / "ws")


@pytest.fixture
def ledger(workspace):
    with SyncLedger.open(workspace.ledger_path) as lg:
        yield lg


# ─── Payload shapes ───────────────────────────────────────────────


def test_payload_sync_run_failed_shape():
    row = {
        "run_id": "run_abc", "action": "fetch", "source_id": "src_x",
        "started_at": "2026-05-17T00:00:00+00:00",
        "finished_at": "2026-05-17T00:00:01+00:00",
        "error_msg": "TransientFetchError(503)",
        "status": "failed",
    }
    p = _payload_sync_run_failed(row)
    assert p["event"] == "sync_run_failed"
    assert p["run_id"] == "run_abc"
    assert p["action"] == "fetch"
    assert p["source_id"] == "src_x"
    assert p["error_msg"] == "TransientFetchError(503)"
    assert "emitted_at" in p


def test_payload_diff_semantic_threshold_shape():
    row = {
        "diff_id": "diff_abc", "new_parsed_id": "parsed_new",
        "old_parsed_id": "parsed_old",
        "additions": 1, "removals": 0, "modifications": 5,
        "report_path": "/x/change_report.md",
    }
    p = _payload_diff_semantic_threshold(row)
    assert p["event"] == "diff_semantic_threshold"
    assert p["modifications"] == 5
    assert p["report_path"] == "/x/change_report.md"


def test_payload_bundle_incompatible_shape():
    p = _payload_bundle_incompatible(
        "bundle_xx", ["ir_version: bundle=2 expected=3"], "run_xyz",
    )
    assert p["event"] == "bundle_incompatible"
    assert p["bundle_id"] == "bundle_xx"
    assert p["issues"] == ["ir_version: bundle=2 expected=3"]


# ─── Config loading ───────────────────────────────────────────────


def test_load_notify_config_defaults_when_missing(workspace):
    cfg = load_notify_config(workspace)
    assert cfg.enabled is True
    assert cfg.webhooks == []
    assert cfg.diff_semantic_threshold_min == 1


def test_load_notify_config_from_yaml(workspace):
    (workspace.root / "notify.yaml").write_text(yaml.safe_dump({
        "enabled": True,
        "diff_semantic_threshold_min": 5,
        "webhooks": [
            {"name": "ops", "url": "https://wh/ops",
             "events": ["sync_run_failed"], "timeout_s": 0.5,
             "bearer": "tok"},
            {"name": "data", "url": "https://wh/data",
             "events": ["diff_semantic_threshold"]},
        ],
    }), encoding="utf-8")
    cfg = load_notify_config(workspace)
    assert cfg.diff_semantic_threshold_min == 5
    assert len(cfg.webhooks) == 2
    assert cfg.webhooks[0].bearer == "tok"
    assert cfg.webhooks[0].accepts("sync_run_failed")
    assert not cfg.webhooks[0].accepts("diff_semantic_threshold")


# ─── End-to-end webhook firing ────────────────────────────────────


def test_notifier_posts_to_webhook(workspace, ledger):
    with _RecorderServer() as srv:
        cfg = NotifyConfig(webhooks=[
            WebhookConfig(name="t", url=srv.url + "/wh",
                          events=["sync_run_failed"], timeout_s=1.0),
        ])
        with Notifier(workspace, ledger, config=cfg) as n:
            n.notify_sync_run_failed({
                "run_id": "run_aaa", "action": "fetch",
                "source_id": "src1", "status": "failed",
                "started_at": "2026-05-17T00:00:00+00:00",
                "finished_at": "2026-05-17T00:00:01+00:00",
                "error_msg": "boom",
            })
            n.wait_for_inflight()
        assert len(srv.recorded) == 1
        rec = srv.recorded[0]
        assert rec["path"] == "/wh"
        assert rec["payload"]["event"] == "sync_run_failed"
        assert rec["payload"]["run_id"] == "run_aaa"


def test_notifier_dedup_suppresses_second_send(workspace, ledger):
    with _RecorderServer() as srv:
        cfg = NotifyConfig(webhooks=[
            WebhookConfig(name="t", url=srv.url + "/wh",
                          events=["sync_run_failed"]),
        ])
        with Notifier(workspace, ledger, config=cfg) as n:
            row = {
                "run_id": "run_dup", "action": "fetch",
                "source_id": "src1", "status": "failed",
                "started_at": "2026-05-17T00:00:00+00:00",
                "finished_at": "2026-05-17T00:00:01+00:00",
                "error_msg": "boom",
            }
            n.notify_sync_run_failed(row)
            n.notify_sync_run_failed(row)  # second call must be dedup'd
            n.wait_for_inflight()
        assert len(srv.recorded) == 1


def test_notifier_event_routing(workspace, ledger):
    """Each webhook only receives events it subscribes to."""
    with _RecorderServer() as srv_a, _RecorderServer() as srv_b:
        cfg = NotifyConfig(webhooks=[
            WebhookConfig(name="ops", url=srv_a.url + "/ops",
                          events=["sync_run_failed"]),
            WebhookConfig(name="data", url=srv_b.url + "/data",
                          events=["diff_semantic_threshold"]),
        ])
        with Notifier(workspace, ledger, config=cfg) as n:
            n.notify_sync_run_failed({
                "run_id": "r1", "action": "fetch", "status": "failed",
                "started_at": "x", "error_msg": "e",
            })
            n.notify_diff_semantic_threshold({
                "diff_id": "d1", "new_parsed_id": "p1", "old_parsed_id": None,
                "additions": 0, "removals": 0, "modifications": 3,
                "report_path": "/r",
            })
            n.wait_for_inflight()
        assert len(srv_a.recorded) == 1
        assert srv_a.recorded[0]["payload"]["event"] == "sync_run_failed"
        assert len(srv_b.recorded) == 1
        assert srv_b.recorded[0]["payload"]["event"] == "diff_semantic_threshold"


def test_notifier_slow_webhook_does_not_block(workspace, ledger):
    """A slow webhook past the 1s budget must drop the send and let
    the orchestrator return promptly. We test by measuring elapsed
    time around notify_* calls."""
    with _RecorderServer(slow_delay_s=2.0) as srv:
        cfg = NotifyConfig(
            webhooks=[WebhookConfig(
                name="slow", url=srv.url + "/slow",
                events=["sync_run_failed"], timeout_s=0.2,
            )],
            send_budget_s=0.2,
        )
        with Notifier(workspace, ledger, config=cfg) as n:
            t0 = time.monotonic()
            n.notify_sync_run_failed({
                "run_id": "r_slow", "action": "fetch", "status": "failed",
                "started_at": "x", "error_msg": "e",
            })
            elapsed = time.monotonic() - t0
            # The notify call itself returns immediately (thread pool).
            assert elapsed < 0.5, (
                f"notify_* must not block on webhooks; took {elapsed:.3f}s"
            )
            # The send itself should fail quickly via the budget.
            n.wait_for_inflight(timeout_s=2.0)


def test_notifier_fallback_stdout_when_no_webhooks(
    workspace, ledger, capsys,
):
    """No webhooks configured + fallback_stdout=True → one JSON line."""
    cfg = NotifyConfig(webhooks=[], fallback_stdout=True)
    with Notifier(workspace, ledger, config=cfg) as n:
        n.notify_sync_run_failed({
            "run_id": "r_so", "action": "fetch", "status": "failed",
            "started_at": "x", "error_msg": "e",
        })
        n.wait_for_inflight()
    out = capsys.readouterr().out
    line = out.strip().splitlines()[-1]
    payload = json.loads(line)
    assert payload["event"] == "sync_run_failed"
    assert payload["run_id"] == "r_so"


def test_notifier_disabled_skips_everything(workspace, ledger, capsys):
    cfg = NotifyConfig(enabled=False)
    with Notifier(workspace, ledger, config=cfg) as n:
        n.notify_sync_run_failed({
            "run_id": "r_off", "action": "fetch", "status": "failed",
            "started_at": "x", "error_msg": "e",
        })
        n.wait_for_inflight()
    assert capsys.readouterr().out == ""


def test_diff_threshold_filter(workspace, ledger):
    """Modifications below the minimum threshold are NOT notified."""
    with _RecorderServer() as srv:
        cfg = NotifyConfig(
            webhooks=[WebhookConfig(
                name="t", url=srv.url + "/wh",
                events=["diff_semantic_threshold"],
            )],
            diff_semantic_threshold_min=5,
        )
        with Notifier(workspace, ledger, config=cfg) as n:
            n.notify_diff_semantic_threshold({
                "diff_id": "d_small", "new_parsed_id": "p", "old_parsed_id": None,
                "additions": 0, "removals": 0, "modifications": 2,
                "report_path": "/r",
            })
            n.notify_diff_semantic_threshold({
                "diff_id": "d_big", "new_parsed_id": "p", "old_parsed_id": None,
                "additions": 0, "removals": 0, "modifications": 10,
                "report_path": "/r",
            })
            n.wait_for_inflight()
        assert len(srv.recorded) == 1
        assert srv.recorded[0]["payload"]["diff_id"] == "d_big"


# ─── Dedup primitives ─────────────────────────────────────────────


def test_dedup_table_helpers(ledger):
    assert _is_duplicate(ledger, "sync_run_failed", "run_x") is False
    _mark_sent(ledger, "sync_run_failed", "run_x")
    assert _is_duplicate(ledger, "sync_run_failed", "run_x") is True
    assert _is_duplicate(ledger, "sync_run_failed", "run_y") is False
    # Different event_kind, same dedup_id, considered distinct.
    assert _is_duplicate(ledger, "bundle_incompatible", "run_x") is False


# ─── Sweep ────────────────────────────────────────────────────────


def test_sweep_picks_up_failed_runs(workspace, ledger):
    """sweep_pending_notifications emits for every failed run not yet
    notified, and respects dedup on re-sweep."""
    # Insert a failed run directly.
    with ledger._conn:  # noqa: SLF001
        ledger._conn.execute(
            "INSERT INTO sync_runs (run_id, action, status, started_at) "
            "VALUES (?, 'fetch', 'failed', '2026-05-17T00:00:00+00:00')",
            ("run_swept",),
        )
        ledger._conn.execute(
            "UPDATE sync_runs SET error_msg='oops' WHERE run_id='run_swept'",
        )
    with _RecorderServer() as srv:
        cfg = NotifyConfig(webhooks=[
            WebhookConfig(name="t", url=srv.url + "/wh",
                          events=["sync_run_failed"]),
        ])
        emitted_1 = sweep_pending_notifications(workspace, ledger, cfg)
        time.sleep(0.05)
        emitted_2 = sweep_pending_notifications(workspace, ledger, cfg)
        assert emitted_1 == 1
        assert emitted_2 == 0  # dedup'd on second sweep
        assert len(srv.recorded) == 1
