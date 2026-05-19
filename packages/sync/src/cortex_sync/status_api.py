"""Read-only HTTP status surface for SYNC.

A UI dashboard wants to know:

  - Which bundle is active?
  - What ran recently, and what failed?
  - What's the latest diff look like?
  - How much disk is the workspace using?

This module exposes those answers over HTTP. Read-only by design —
no endpoint mutates state; reindex stays CLI-driven. The constraint
from the Wave I requirements: "UI may expose status, but full
reindex can remain CLI-driven."

Security defaults:

  * Binds 127.0.0.1 by default. Refuses to bind 0.0.0.0 without an
    explicit `--bind-public` flag, with a warning to stderr.
  * No authentication baked in. Operators expose this through a
    reverse proxy (nginx, Caddy) that handles auth+TLS. A bind to
    127.0.0.1 in a multi-tenant deployment is meant to be paired
    with an internal proxy.

Endpoints:

    GET /sync/status
        Summary: active bundle, recent runs, latest bundles, disk usage.

    GET /sync/runs?limit=N&offset=O&status=X
        Paginated sync_runs in reverse chronological order.

    GET /sync/runs/{run_id}
        One run with its full payload_json (parsed back into a dict).

    GET /sync/bundles
        All built_bundles in reverse chronological order.

    GET /sync/diffs/{diff_id}/report
        The markdown change_report.md as text/markdown.

Run with:
    python -m cortex_sync.status_api --workspace ./sync_workspace
"""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse

from cortex_sync.ledger import SyncLedger
from cortex_sync.workspace import Workspace


log = logging.getLogger(__name__)


def _disk_usage(root: Path) -> dict:
    """Sum file sizes under `root`, broken down by major subdir."""
    breakdown: dict[str, int] = {}
    for sub in ("sources", "parsed", "bundles", "artifacts"):
        d = root / sub
        if not d.exists():
            breakdown[sub] = 0
            continue
        total = 0
        for p in d.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    continue
        breakdown[sub] = total
    breakdown["total"] = sum(breakdown.values())
    return breakdown


def _file_size_memory_estimate(
    workspace: Workspace, bundle_id: str,
) -> dict:
    """Coarse memory estimate from file sizes when no live factory
    is available. Assumes manifest.sqlite ≈ chunks size and
    lexical_cache.sqlite ≈ posting-list size when present.

    Aim is the same ±20% accuracy bar as the live estimate. The bundle
    isn't loaded so we can't measure exactly; we report the disk
    sizes plus a fixed sqlite-cache assumption.
    """
    bundle_dir = workspace.bundles_root / bundle_id
    manifest_path = bundle_dir / "manifest.sqlite"
    cache_path = bundle_dir / "lexical_cache.sqlite"
    manifest_bytes = (
        manifest_path.stat().st_size if manifest_path.exists() else 0
    )
    cache_bytes = (
        cache_path.stat().st_size if cache_path.exists() else 0
    )
    # SQLite's default cache_size is 2000 pages × 4096B page_size.
    SQLITE_CACHE = 2000 * 4096
    return {
        "bundle_id": bundle_id,
        "source": "file_size_estimate",
        "manifest_bytes": manifest_bytes,
        "lexical_cache_bytes": cache_bytes,
        "manifest_cache_bytes": SQLITE_CACHE,
        "total_bytes": manifest_bytes + cache_bytes + SQLITE_CACHE,
    }


def _decode_payload(raw: str | None) -> dict | None:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw}


def build_app(
    workspace: Workspace,
    factory: "VerifyEngineFactory | None" = None,
) -> FastAPI:
    """Build a FastAPI app bound to a specific workspace.

    Each request opens a short-lived SyncLedger so the API is safe
    against the workspace being touched concurrently by sync CLI runs.

    When `factory` is provided, the /sync/status endpoint reports
    the live `memory_estimate()` from the running engine. This is
    the recommended deployment (run the API in the same process as
    the verify server). When no factory is provided, /sync/status
    falls back to a coarse file-size-based estimate from the active
    bundle's manifest + cache files on disk — useful for read-only
    status servers running separately from the verify process.
    """
    app = FastAPI(
        title="cortex-sync status API",
        description="Read-only status surface for SYNC.",
        version="1.0.0",
    )

    @app.get("/sync/status")
    def status() -> dict:
        with SyncLedger.open(workspace.ledger_path) as ledger:
            active = ledger.current_active()
            prev = ledger.previous_active()
            recent_runs = ledger.recent_runs(5)
            bundles = ledger.list_bundles()[:5]
            # Memory estimate: live from factory if available; else
            # a coarse file-size estimate from the active bundle.
            memory: dict | None = None
            if factory is not None:
                try:
                    memory = factory.memory_estimate()
                except Exception:  # noqa: BLE001
                    memory = None
            if memory is None and active is not None:
                memory = _file_size_memory_estimate(
                    workspace, active.bundle_id,
                )
            return {
                "workspace": str(workspace.root),
                "active": (
                    {"bundle_id": active.bundle_id,
                     "switched_at": active.switched_at.isoformat(),
                     "reason": active.reason}
                    if active else None
                ),
                "previous": (
                    {"bundle_id": prev.bundle_id,
                     "switched_at": prev.switched_at.isoformat(),
                     "reason": prev.reason}
                    if prev else None
                ),
                "recent_runs": [
                    {
                        "run_id": r.run_id, "action": r.action,
                        "status": r.status,
                        "started_at": r.started_at.isoformat(),
                        "finished_at": (
                            r.finished_at.isoformat()
                            if r.finished_at else None
                        ),
                        "source_id": r.source_id,
                    }
                    for r in recent_runs
                ],
                "latest_bundles": bundles,
                "disk_usage_bytes": _disk_usage(workspace.root),
                "active_bundle_memory": memory,
            }

    @app.get("/sync/runs")
    def runs(
        limit: int = Query(20, ge=1, le=200),
        offset: int = Query(0, ge=0),
        status: str | None = Query(None),
    ) -> dict:
        with SyncLedger.open(workspace.ledger_path) as ledger:
            sql = "SELECT * FROM sync_runs"
            params: list = []
            if status is not None:
                sql += " WHERE status = ?"
                params.append(status)
            sql += " ORDER BY started_at DESC LIMIT ? OFFSET ?"
            params += [limit, offset]
            rows = ledger._conn.execute(sql, params).fetchall()  # noqa: SLF001
            total_row = ledger._conn.execute(  # noqa: SLF001
                "SELECT COUNT(*) AS n FROM sync_runs"
                + (" WHERE status = ?" if status else ""),
                [status] if status else [],
            ).fetchone()
            return {
                "items": [
                    {
                        "run_id": r["run_id"], "action": r["action"],
                        "status": r["status"],
                        "started_at": r["started_at"],
                        "finished_at": r["finished_at"],
                        "source_id": r["source_id"],
                        "error_msg": r["error_msg"],
                    } for r in rows
                ],
                "limit": limit, "offset": offset,
                "total": total_row["n"],
            }

    @app.get("/sync/runs/{run_id}")
    def run_detail(run_id: str) -> dict:
        with SyncLedger.open(workspace.ledger_path) as ledger:
            r = ledger._conn.execute(  # noqa: SLF001
                "SELECT * FROM sync_runs WHERE run_id=?", (run_id,),
            ).fetchone()
            if r is None:
                raise HTTPException(status_code=404, detail="run not found")
            return {
                "run_id": r["run_id"], "action": r["action"],
                "status": r["status"],
                "started_at": r["started_at"],
                "finished_at": r["finished_at"],
                "source_id": r["source_id"],
                "error_msg": r["error_msg"],
                "payload": _decode_payload(r["payload_json"]),
            }

    @app.get("/sync/bundles")
    def bundles() -> dict:
        with SyncLedger.open(workspace.ledger_path) as ledger:
            return {"items": ledger.list_bundles()}

    @app.get("/sync/diffs/{diff_id}/report", response_class=PlainTextResponse)
    def diff_report(diff_id: str) -> str:
        with SyncLedger.open(workspace.ledger_path) as ledger:
            d = ledger.get_diff_by_id(diff_id)
            if d is None:
                raise HTTPException(
                    status_code=404, detail="diff not found",
                )
            path = Path(d["report_path"])
            if not path.exists():
                raise HTTPException(
                    status_code=410,
                    detail=f"report file missing at {path}",
                )
            return path.read_text(encoding="utf-8")

    return app


# ─── CLI entry point ──────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="cortex sync status-api")
    parser.add_argument(
        "--workspace", default=os.environ.get(
            "CORTEX_SYNC_WORKSPACE", "./sync_workspace",
        ),
    )
    parser.add_argument(
        "--host", default="127.0.0.1",
        help="Bind host (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port", type=int, default=8765,
        help="Bind port (default: 8765).",
    )
    parser.add_argument(
        "--bind-public", action="store_true",
        help="REQUIRED to bind a non-127.0.0.1 host. Refuses to bind "
             "0.0.0.0 without this flag.",
    )
    args = parser.parse_args(argv)

    if args.host not in ("127.0.0.1", "localhost", "::1") \
            and not args.bind_public:
        print(
            f"error: refusing to bind {args.host!r}. The Wave-K "
            f"default is 127.0.0.1 only. Pass --bind-public to "
            f"confirm you want the status API reachable from off-host.",
            file=sys.stderr,
        )
        return 2
    if args.host == "0.0.0.0" and args.bind_public:
        print(
            "warning: binding 0.0.0.0 — make sure this host is "
            "behind a reverse proxy that handles auth+TLS.",
            file=sys.stderr,
        )

    import uvicorn
    workspace = Workspace.at(args.workspace)
    app = build_app(workspace)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
