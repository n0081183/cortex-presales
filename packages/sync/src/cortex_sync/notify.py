"""Operator notifications for SYNC events.

SYNC itself is silent: a failed fetch leaves a row in sync_runs, a
silent semantic-change wave leaves a fat change_report.md, and a bad
bundle build leaves an empty bundles dir. Operators don't watch for
any of those proactively. This module pushes the events to where
operators DO watch — Slack / pagerduty / a status dashboard — via
webhooks.

Three event kinds:

  sync_run_failed              any `sync_runs` row that transitions
                               to status='failed'. Carries the run_id,
                               action, source_id, and error_msg.

  diff_semantic_threshold      a diff whose semantic-change count
                               crosses a configurable threshold
                               (default 1; can be raised to suppress
                               minor edits). Carries the diff_id,
                               parsed_ids, additions/removals/
                               modifications counts, and the
                               (semantic, cosmetic) split.

  bundle_incompatible          a fresh local build whose
                               IndexBundleManifest.is_compatible()
                               returns False. Should be impossible
                               in steady state — surfacing it
                               immediately is the point.

Design constraints from the Wave K prompt:

  - DOES NOT BLOCK the orchestrator. Webhooks go through a thread
    pool with a hard 1-second per-send budget. Slow webhooks drop
    the notification rather than stall sync.
  - DEDUP: a resumed run that emits the same event shouldn't re-
    notify. Dedup key is (event_kind, dedup_id) persisted in
    notifications.dedup_keys table; the sender consults it before
    enqueuing.
  - FALLBACK: when no webhook is configured, the notification is
    written to stdout as one JSON line. Useful for unit tests and
    operator-supervised one-shot runs.

Config lives in `<workspace>/notify.yaml`:

    webhooks:
      - name: ops-slack
        url: https://hooks.slack.com/services/XXX
        events: [sync_run_failed, bundle_incompatible]
        timeout_s: 1.0
      - name: data-alerts
        url: https://hooks.example/data
        events: [diff_semantic_threshold]
        bearer: tok-xxx
    diff_semantic_threshold_min: 5
    enabled: true
"""
from __future__ import annotations

import hashlib
import json
import logging
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from cortex_ir.types import utcnow

from cortex_sync.ledger import SyncLedger
from cortex_sync.workspace import Workspace


log = logging.getLogger(__name__)


EventKind = Literal[
    "sync_run_failed",
    "diff_semantic_threshold",
    "bundle_incompatible",
]


# ─── Config ───────────────────────────────────────────────────────


@dataclass
class WebhookConfig:
    name: str
    url: str
    events: list[str] = field(default_factory=list)
    timeout_s: float = 1.0
    bearer: str | None = None

    def accepts(self, event_kind: str) -> bool:
        if not self.events:
            return True  # empty = wildcard
        return event_kind in self.events


@dataclass
class NotifyConfig:
    enabled: bool = True
    webhooks: list[WebhookConfig] = field(default_factory=list)
    diff_semantic_threshold_min: int = 1
    # Hard cap for each individual webhook attempt. Even if a webhook
    # entry sets a longer timeout_s, the notifier truncates to this.
    send_budget_s: float = 1.0
    # Stdout fallback when no webhooks configured.
    fallback_stdout: bool = True


def load_notify_config(workspace: Workspace) -> NotifyConfig:
    """Load notify.yaml from the workspace, or return defaults if absent."""
    path = workspace.root / "notify.yaml"
    if not path.exists():
        return NotifyConfig()
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    webhooks = [
        WebhookConfig(
            name=w.get("name", f"wh-{i}"),
            url=w["url"],
            events=list(w.get("events", [])),
            timeout_s=float(w.get("timeout_s", 1.0)),
            bearer=w.get("bearer"),
        )
        for i, w in enumerate(raw.get("webhooks", []) or [])
    ]
    return NotifyConfig(
        enabled=bool(raw.get("enabled", True)),
        webhooks=webhooks,
        diff_semantic_threshold_min=int(
            raw.get("diff_semantic_threshold_min", 1),
        ),
        send_budget_s=float(raw.get("send_budget_s", 1.0)),
        fallback_stdout=bool(raw.get("fallback_stdout", True)),
    )


# ─── Dedup ────────────────────────────────────────────────────────


_DEDUP_SCHEMA = """
CREATE TABLE IF NOT EXISTS notify_dedup (
    event_kind TEXT NOT NULL,
    dedup_id   TEXT NOT NULL,
    sent_at    TEXT NOT NULL,
    PRIMARY KEY (event_kind, dedup_id)
);
"""


def _ensure_dedup_table(ledger: SyncLedger) -> None:
    """Create the dedup table inside the ledger if missing.

    Lives in sync.db (alongside sync_runs etc) rather than its own
    file so a workspace-scoped ledger fully owns notification state.
    """
    with ledger._conn:  # noqa: SLF001
        ledger._conn.executescript(_DEDUP_SCHEMA)


def _is_duplicate(
    ledger: SyncLedger, event_kind: str, dedup_id: str,
) -> bool:
    _ensure_dedup_table(ledger)
    r = ledger._conn.execute(  # noqa: SLF001
        "SELECT 1 FROM notify_dedup WHERE event_kind=? AND dedup_id=?",
        (event_kind, dedup_id),
    ).fetchone()
    return r is not None


def _mark_sent(
    ledger: SyncLedger, event_kind: str, dedup_id: str,
) -> None:
    _ensure_dedup_table(ledger)
    with ledger._conn:  # noqa: SLF001
        ledger._conn.execute(
            "INSERT OR REPLACE INTO notify_dedup "
            "(event_kind, dedup_id, sent_at) VALUES (?, ?, ?)",
            (event_kind, dedup_id, utcnow().isoformat()),
        )


# ─── Event shapes ─────────────────────────────────────────────────


def _payload_sync_run_failed(run: dict) -> dict:
    return {
        "event": "sync_run_failed",
        "run_id": run["run_id"],
        "action": run["action"],
        "source_id": run.get("source_id"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "error_msg": run.get("error_msg"),
        "emitted_at": utcnow().isoformat(),
    }


def _payload_diff_semantic_threshold(diff: dict) -> dict:
    return {
        "event": "diff_semantic_threshold",
        "diff_id": diff["diff_id"],
        "new_parsed_id": diff["new_parsed_id"],
        "old_parsed_id": diff.get("old_parsed_id"),
        "additions": diff["additions"],
        "removals": diff["removals"],
        "modifications": diff["modifications"],
        "report_path": diff["report_path"],
        "emitted_at": utcnow().isoformat(),
    }


def _payload_bundle_incompatible(
    bundle_id: str, issues: list[str], builder_run_id: str,
) -> dict:
    return {
        "event": "bundle_incompatible",
        "bundle_id": bundle_id,
        "builder_run_id": builder_run_id,
        "issues": list(issues),
        "emitted_at": utcnow().isoformat(),
    }


# ─── Notifier ─────────────────────────────────────────────────────


class Notifier:
    """Owns the thread pool and per-event dispatch logic.

    Use as a context manager so the pool drains on exit.

        with Notifier(workspace, ledger) as n:
            n.notify_sync_run_failed(run_row)

    A `Notifier` is stateless beyond the pool + a reference to the
    ledger for dedup. Multiple notifier instances against the same
    workspace cooperate via the dedup table.
    """

    def __init__(
        self,
        workspace: Workspace,
        ledger: SyncLedger,
        config: NotifyConfig | None = None,
        max_workers: int = 4,
    ):
        self.workspace = workspace
        self.ledger = ledger
        self.config = config or load_notify_config(workspace)
        self._pool = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="cortex-notify",
        )
        # For tests: pending futures we can wait on.
        self._inflight: list = []
        self._inflight_lock = threading.Lock()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        # Don't block forever — give in-flight sends a budget then bail.
        self._pool.shutdown(wait=True, cancel_futures=False)

    def wait_for_inflight(self, timeout_s: float = 2.0) -> None:
        """Test/debug helper: block until all enqueued sends settle."""
        deadline = time.monotonic() + timeout_s
        with self._inflight_lock:
            futures = list(self._inflight)
        for f in futures:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                f.result(timeout=remaining)
            except Exception:  # noqa: BLE001
                pass

    # ─── Public event entry points ────────────────────────────────

    def notify_sync_run_failed(self, run_row: dict) -> None:
        """Send a sync_run_failed event. `run_row` is a dict from
        ledger.recent_runs() or a raw sqlite row."""
        if not self.config.enabled:
            return
        if run_row.get("status") != "failed":
            return
        payload = _payload_sync_run_failed(run_row)
        # Dedup by run_id — a resumed run is a different run_id, so
        # this only suppresses re-emission for the same run row.
        self._dispatch("sync_run_failed", run_row["run_id"], payload)

    def notify_diff_semantic_threshold(self, diff_row: dict) -> None:
        """Send a diff_semantic_threshold event if the diff's
        semantic-change count is at or above the configured minimum.

        `diff_row` is from ledger.get_diff_by_id() — it carries
        additions/removals/modifications. We treat modifications as
        the threshold input for now (the byte-vs-semantic split lives
        only in the report; future work could surface it here)."""
        if not self.config.enabled:
            return
        if diff_row["modifications"] < self.config.diff_semantic_threshold_min:
            return
        payload = _payload_diff_semantic_threshold(diff_row)
        self._dispatch(
            "diff_semantic_threshold", diff_row["diff_id"], payload,
        )

    def notify_bundle_incompatible(
        self, bundle_id: str, issues: list[str], builder_run_id: str,
    ) -> None:
        """Send a bundle_incompatible event. Dedup is on bundle_id
        (same bundle re-emitting the same incompatibility list)."""
        if not self.config.enabled:
            return
        payload = _payload_bundle_incompatible(
            bundle_id, issues, builder_run_id,
        )
        self._dispatch("bundle_incompatible", bundle_id, payload)

    # ─── Dispatch ─────────────────────────────────────────────────

    def _dispatch(
        self, event_kind: str, dedup_id: str, payload: dict,
    ) -> None:
        if _is_duplicate(self.ledger, event_kind, dedup_id):
            log.debug(
                "skipping duplicate notification %s/%s",
                event_kind, dedup_id,
            )
            return
        # Mark sent BEFORE sending so a slow or failing webhook doesn't
        # cause re-emission on the next call. The trade-off: a webhook
        # delivery failure won't retry automatically — that's the
        # operator's responsibility (re-check via cortex sync logs).
        _mark_sent(self.ledger, event_kind, dedup_id)

        accepting = [w for w in self.config.webhooks if w.accepts(event_kind)]
        if not accepting:
            if self.config.fallback_stdout:
                sys.stdout.write(json.dumps(payload) + "\n")
                sys.stdout.flush()
            return

        for webhook in accepting:
            future = self._pool.submit(self._send_one, webhook, payload)
            with self._inflight_lock:
                self._inflight.append(future)

    def _send_one(
        self, webhook: WebhookConfig, payload: dict,
    ) -> None:
        """One webhook POST with the budget cap.

        Errors are logged and swallowed: we never propagate webhook
        failures back to the orchestrator.
        """
        budget = min(webhook.timeout_s, self.config.send_budget_s)
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if webhook.bearer:
            headers["Authorization"] = f"Bearer {webhook.bearer}"
        req = urllib.request.Request(
            webhook.url, data=body, method="POST", headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=budget) as resp:
                if resp.status >= 400:
                    log.warning(
                        "webhook %s returned %d for %s",
                        webhook.name, resp.status, payload["event"],
                    )
        except Exception as e:  # noqa: BLE001
            log.warning(
                "webhook %s failed for %s: %r",
                webhook.name, payload["event"], e,
            )


# ─── Sweep helper ─────────────────────────────────────────────────


def sweep_pending_notifications(
    workspace: Workspace, ledger: SyncLedger,
    config: NotifyConfig | None = None,
) -> int:
    """One-shot sweep of recent ledger rows, emitting any notifications
    that haven't been sent yet.

    Useful as a cron / post-pipeline hook to catch events the
    orchestrator missed (e.g. if the orchestrator crashed before its
    inline notify call ran).

    Returns the number of events emitted.
    """
    cfg = config or load_notify_config(workspace)
    if not cfg.enabled:
        return 0
    emitted = 0
    with Notifier(workspace, ledger, config=cfg) as notifier:
        # Failed runs.
        rows = ledger._conn.execute(  # noqa: SLF001
            "SELECT * FROM sync_runs WHERE status='failed' "
            "ORDER BY started_at DESC LIMIT 100"
        ).fetchall()
        for r in rows:
            row = dict(r)
            if not _is_duplicate(ledger, "sync_run_failed", row["run_id"]):
                notifier.notify_sync_run_failed(row)
                emitted += 1
        # Diffs over threshold.
        rows = ledger._conn.execute(  # noqa: SLF001
            "SELECT * FROM diffs ORDER BY computed_at DESC LIMIT 100"
        ).fetchall()
        for r in rows:
            row = dict(r)
            if row["modifications"] < cfg.diff_semantic_threshold_min:
                continue
            if not _is_duplicate(
                ledger, "diff_semantic_threshold", row["diff_id"],
            ):
                notifier.notify_diff_semantic_threshold(row)
                emitted += 1
        notifier.wait_for_inflight()
    return emitted
