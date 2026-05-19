"""`cortex sync` subcommand tree.

Usage:
  cortex sync sources add --id X --label L --base-url U --kind mock|cortex_docs_sync_v3|http_get
  cortex sync sources list
  cortex sync fetch <source_id>
  cortex sync parse <snapshot_id>
  cortex sync diff <new_parsed_id> [--against <old_parsed_id>]
  cortex sync build <parsed_id> [--remote local|runpod] [--diff <diff_id>]
  cortex sync package <bundle_id>
  cortex sync import <artifact_path> [--expect-sha <hex>]
  cortex sync switch <bundle_id>
  cortex sync rollback
  cortex sync status
  cortex sync list snapshots|parsed|bundles|artifacts|runs
  cortex sync logs <run_id>
  cortex sync run <source_id>
  cortex sync reindex <parsed_id> [--remote local|runpod] [--wait]

All commands take `--workspace <dir>` (default: $CORTEX_SYNC_WORKSPACE
or ./sync_workspace).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from cortex_sync.ir import SourceDefinition
from cortex_sync.ledger import SyncLedger
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.workspace import Workspace


def _default_manifest_schema() -> Path:
    """Locate the corpus manifest schema. Same trick the generate CLI
    uses: walk up from this file to the repo root, then go down."""
    here = Path(__file__).resolve()
    # packages/sync/src/cortex_sync/cli.py → parents[4] = repo root
    return (here.parents[4] / "packages/corpus/src/cortex_corpus/"
            "schema/manifest.sql")


def _open_engine(args) -> SyncEngine:
    workspace = Workspace.at(args.workspace)
    ledger = SyncLedger.open(workspace.ledger_path)
    schema = Path(args.manifest_schema or _default_manifest_schema())
    if not schema.exists():
        print(f"error: manifest schema not found at {schema}", file=sys.stderr)
        sys.exit(2)
    return SyncEngine(
        workspace=workspace, ledger=ledger,
        manifest_schema_path=schema,
    )


# ─── command handlers ────────────────────────────────────────────


def _cmd_sources_add(args) -> int:
    ws = Workspace.at(args.workspace)
    ledger = SyncLedger.open(ws.ledger_path)
    opts: dict[str, object] = {}
    if args.fixture_root:
        opts["fixture_root"] = args.fixture_root
    if args.offline_root:
        opts["offline_root"] = args.offline_root
    if args.profile:
        opts["profile"] = args.profile
    src = SourceDefinition(
        source_id=args.id, label=args.label, base_url=args.base_url,
        fetcher_kind=args.kind, enabled=not args.disabled, options=opts,
    )
    ledger.register_source(src)
    print(f"registered source {src.source_id}")
    return 0


def _cmd_sources_list(args) -> int:
    ws = Workspace.at(args.workspace)
    ledger = SyncLedger.open(ws.ledger_path)
    for s in ledger.list_sources():
        enabled = "on " if s.enabled else "off"
        print(f"[{enabled}] {s.source_id:24s} {s.fetcher_kind:24s} {s.label}")
    return 0


def _cmd_fetch(args) -> int:
    engine = _open_engine(args)
    snap = engine.fetch(args.source_id)
    print(f"snapshot_id={snap.snapshot_id} docs={len(snap.documents)} "
          f"sha={snap.content_sha256[:12]}")
    print(f"  storage_path={snap.storage_path}")
    return 0


def _cmd_parse(args) -> int:
    engine = _open_engine(args)
    parsed = engine.parse(args.snapshot_id)
    print(f"parsed_id={parsed.parsed_id} chunks={parsed.chunk_count}")
    print(f"  storage_path={parsed.storage_path}")
    return 0


def _cmd_diff(args) -> int:
    engine = _open_engine(args)
    summary = engine.diff(args.new_parsed_id, args.against)
    print(f"diff_id={summary.diff_id}")
    print(f"  +{summary.additions} -{summary.removals} "
          f"~{summary.modifications}")
    print(f"  report={summary.report_path}")
    return 0


def _cmd_build(args) -> int:
    engine = _open_engine(args)
    bundle_id = engine.build(
        args.parsed_id, diff_id=args.diff, adapter=args.remote,
    )
    print(f"bundle_id={bundle_id}")
    return 0


def _cmd_package(args) -> int:
    engine = _open_engine(args)
    art = engine.package(args.bundle_id)
    print(f"artifact_id={art.artifact_id}")
    print(f"  path={art.storage_path}")
    print(f"  sha256={art.content_sha256}")
    print(f"  size={art.size_bytes} bytes")
    return 0


def _cmd_import(args) -> int:
    engine = _open_engine(args)
    bundle_id = engine.import_(
        Path(args.artifact_path), expected_sha256=args.expect_sha,
    )
    print(f"imported bundle_id={bundle_id}")
    return 0


def _cmd_switch(args) -> int:
    engine = _open_engine(args)
    bid = engine.switch(args.bundle_id)
    print(f"active bundle: {bid}")
    return 0


def _cmd_rollback(args) -> int:
    engine = _open_engine(args)
    bid = engine.rollback()
    print(f"rolled back to bundle: {bid}")
    return 0


def _cmd_status(args) -> int:
    ws = Workspace.at(args.workspace)
    ledger = SyncLedger.open(ws.ledger_path)
    active = ledger.current_active()
    prev = ledger.previous_active()
    print(f"workspace: {ws.root}")
    print(f"active:    {active.bundle_id if active else '(none)'}")
    print(f"previous:  {prev.bundle_id if prev else '(none)'}")
    bundles = ledger.list_bundles()
    artifacts = ledger.list_artifacts()
    print(f"bundles:   {len(bundles)}")
    print(f"artifacts: {len(artifacts)}")
    runs = ledger.recent_runs(5)
    print(f"recent runs:")
    for r in runs:
        print(f"  [{r.status}] {r.action:10s} run={r.run_id} "
              f"started={r.started_at.isoformat()}")
    return 0


def _cmd_list(args) -> int:
    ws = Workspace.at(args.workspace)
    ledger = SyncLedger.open(ws.ledger_path)
    if args.what == "bundles":
        for b in ledger.list_bundles():
            print(f"{b['bundle_id']:32s}  chunks={b['chunk_count']:>5d}  "
                  f"docs={b['document_count']:>3d}  "
                  f"built_at={b['built_at']}")
    elif args.what == "artifacts":
        for a in ledger.list_artifacts():
            print(f"{a['artifact_id']:32s}  "
                  f"size={a['size_bytes']:>8d}  "
                  f"bundle={a['bundle_id']}")
    elif args.what == "runs":
        for r in ledger.recent_runs(20):
            print(f"[{r.status:9s}] {r.action:10s} {r.run_id} "
                  f"started={r.started_at.isoformat()}")
    elif args.what == "snapshots":
        rows = ledger._conn.execute(  # noqa: SLF001
            "SELECT snapshot_id, source_id, fetched_at, document_count "
            "FROM raw_snapshots ORDER BY fetched_at DESC"
        ).fetchall()
        for r in rows:
            print(f"{r['snapshot_id']:32s}  src={r['source_id']:20s}  "
                  f"docs={r['document_count']:>3d}  "
                  f"fetched={r['fetched_at']}")
    elif args.what == "parsed":
        rows = ledger._conn.execute(  # noqa: SLF001
            "SELECT parsed_id, raw_snapshot_id, chunk_count, parsed_at "
            "FROM parsed_snapshots ORDER BY parsed_at DESC"
        ).fetchall()
        for r in rows:
            print(f"{r['parsed_id']:32s}  "
                  f"chunks={r['chunk_count']:>5d}  "
                  f"raw={r['raw_snapshot_id']}")
    else:
        print(f"unknown list target: {args.what!r}", file=sys.stderr)
        return 2
    return 0


def _cmd_logs(args) -> int:
    ws = Workspace.at(args.workspace)
    ledger = SyncLedger.open(ws.ledger_path)
    rows = ledger._conn.execute(  # noqa: SLF001
        "SELECT * FROM sync_runs WHERE run_id=?", (args.run_id,),
    ).fetchall()
    if not rows:
        print(f"no such run: {args.run_id}", file=sys.stderr)
        return 1
    r = dict(rows[0])
    print(json.dumps(r, indent=2, default=str))
    return 0


def _cmd_run(args) -> int:
    engine = _open_engine(args)
    out = engine.run_source(args.source_id)
    print(json.dumps(out, indent=2))
    return 0


def _cmd_reindex(args) -> int:
    engine = _open_engine(args)
    bundle_id = engine.reindex(
        args.parsed_id, adapter=args.remote,
    )
    print(f"reindex complete: bundle_id={bundle_id}")
    return 0


def _cmd_gc(args) -> int:
    from cortex_sync.gc import apply_gc, plan_gc

    workspace = Workspace.at(args.workspace)
    with SyncLedger.open(workspace.ledger_path) as ledger:
        try:
            plan = plan_gc(
                workspace=workspace, ledger=ledger,
                keep_active=args.keep_active,
                keep_latest=args.keep_latest,
            )
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(plan.summary())
        if plan.refusals:
            print()
            print("REFUSALS — these will NOT be deleted:")
            for r in plan.refusals:
                print(f"  - {r}")
        if not args.apply:
            print("")
            print(f"DRY-RUN: would delete {plan.total_deletions()} items.")
            print("Re-run with --apply to actually delete.")
            return 0
        counts = apply_gc(workspace, ledger, plan)
        print("")
        print(f"Deleted: artifacts={counts['artifacts']} "
              f"bundles={counts['bundles']} "
              f"parsed={counts['parsed']} "
              f"raw={counts['raw']}")
        return 0


# ─── parser construction ─────────────────────────────────────────


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cortex sync")
    parser.add_argument(
        "--workspace", default=os.environ.get(
            "CORTEX_SYNC_WORKSPACE", "./sync_workspace",
        ),
        help="Workspace root (default: $CORTEX_SYNC_WORKSPACE or ./sync_workspace)",
    )
    parser.add_argument(
        "--manifest-schema", default=None,
        help="Override the path to manifest.sql (used by the builder).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # sources
    sources = sub.add_parser("sources", help="Manage upstream sources")
    sources_sub = sources.add_subparsers(dest="sources_cmd", required=True)
    add = sources_sub.add_parser("add", help="Register a source")
    add.add_argument("--id", required=True)
    add.add_argument("--label", required=True)
    add.add_argument("--base-url", required=True)
    add.add_argument("--kind", choices=["mock", "cortex_docs_sync_v3", "http_get"],
                     required=True)
    add.add_argument("--fixture-root", default=None,
                     help="For MockFetcher: directory of fixture YAML files.")
    add.add_argument("--offline-root", default=None,
                     help="For cortex_docs_sync_v3: pre-recorded sync_output dir.")
    add.add_argument("--profile", default=None,
                     help="For cortex_docs_sync_v3: profile name to pass to the tool.")
    add.add_argument("--disabled", action="store_true")
    add.set_defaults(func=_cmd_sources_add)
    ls = sources_sub.add_parser("list", help="List sources")
    ls.set_defaults(func=_cmd_sources_list)

    # stage commands
    p = sub.add_parser("fetch")
    p.add_argument("source_id")
    p.set_defaults(func=_cmd_fetch)

    p = sub.add_parser("parse")
    p.add_argument("snapshot_id")
    p.set_defaults(func=_cmd_parse)

    p = sub.add_parser("diff")
    p.add_argument("new_parsed_id")
    p.add_argument("--against", default=None)
    p.set_defaults(func=_cmd_diff)

    p = sub.add_parser("build")
    p.add_argument("parsed_id")
    p.add_argument("--remote", choices=["local", "runpod"], default="local")
    p.add_argument("--diff", default=None)
    p.set_defaults(func=_cmd_build)

    p = sub.add_parser("package")
    p.add_argument("bundle_id")
    p.set_defaults(func=_cmd_package)

    p = sub.add_parser("import")
    p.add_argument("artifact_path")
    p.add_argument("--expect-sha", default=None)
    p.set_defaults(func=_cmd_import)

    p = sub.add_parser("switch")
    p.add_argument("bundle_id")
    p.set_defaults(func=_cmd_switch)

    p = sub.add_parser("rollback")
    p.set_defaults(func=_cmd_rollback)

    p = sub.add_parser("status")
    p.set_defaults(func=_cmd_status)

    p = sub.add_parser("list")
    p.add_argument(
        "what",
        choices=["bundles", "artifacts", "runs", "snapshots", "parsed"],
    )
    p.set_defaults(func=_cmd_list)

    p = sub.add_parser("logs")
    p.add_argument("run_id")
    p.set_defaults(func=_cmd_logs)

    p = sub.add_parser("run", help="Full pipeline for one source")
    p.add_argument("source_id")
    p.set_defaults(func=_cmd_run)

    p = sub.add_parser("reindex", help="Rebuild from an existing parsed snapshot")
    p.add_argument("parsed_id")
    p.add_argument("--remote", choices=["local", "runpod"], default="local")
    p.set_defaults(func=_cmd_reindex)

    p = sub.add_parser("gc", help="Prune old snapshots / bundles / artifacts")
    p.add_argument(
        "--keep-active", action="store_true", required=True,
        help="MANDATORY: explicit confirmation that the active "
             "bundle is preserved.",
    )
    p.add_argument(
        "--keep-latest", type=int, default=3,
        help="Keep the N most recent of each kind (default 3).",
    )
    p.add_argument(
        "--apply", action="store_true",
        help="Actually delete. Without this flag the run is dry-only.",
    )
    p.set_defaults(func=_cmd_gc)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
