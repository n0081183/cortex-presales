"""Server entry point for the Cortex Presales web UI.

Run with:
    python -m cortex_web.server --workspace ./sync_workspace

Production: bind 127.0.0.1; put nginx/Caddy in front for TLS + auth.
Same security defaults as the Wave K status API: refuses to bind a
non-loopback host without `--bind-public`.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import uvicorn

from cortex_sync.workspace import Workspace
from cortex_web.api import build_app


REPO = Path(__file__).resolve().parents[5]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cortex web server")
    parser.add_argument(
        "--workspace",
        default=os.environ.get(
            "CORTEX_SYNC_WORKSPACE", "./sync_workspace",
        ),
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind-public", action="store_true")
    parser.add_argument(
        "--cors-dev", action="store_true",
        help="Allow http://localhost:5173 (Vite dev server) with "
             "credentials. Never pass this in production.",
    )
    parser.add_argument(
        "--static-dir",
        default=str(
            REPO / "packages/web/frontend/dist",
        ),
        help="Directory of the built SPA. Defaults to the Vite "
             "build output. Pass an empty string to disable.",
    )
    parser.add_argument(
        "--ontology",
        default=str(REPO / "corpus/ontology/cortex.yaml"),
    )
    parser.add_argument(
        "--aliases",
        default=str(REPO / "corpus/aliases.yaml"),
    )
    parser.add_argument(
        "--manifest-schema",
        default=str(
            REPO / "packages/corpus/src/cortex_corpus/"
                   "schema/manifest.sql",
        ),
    )
    parser.add_argument(
        "--audit-schema",
        default=str(
            REPO / "packages/audit/src/cortex_audit/"
                   "schema/audit.sql",
        ),
    )
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)

    if args.host not in ("127.0.0.1", "localhost", "::1") \
            and not args.bind_public:
        print(
            f"error: refusing to bind {args.host!r}. Pass --bind-public "
            f"to confirm an off-host bind.", file=sys.stderr,
        )
        return 2
    if args.host == "0.0.0.0" and args.bind_public:
        print(
            "warning: binding 0.0.0.0 — put a reverse proxy in front "
            "for TLS and auth.", file=sys.stderr,
        )

    logging.basicConfig(level=args.log_level.upper())
    workspace = Workspace.at(args.workspace)
    static_dir = (
        Path(args.static_dir) if args.static_dir else None
    )
    app = build_app(
        workspace,
        ontology_path=Path(args.ontology),
        aliases_path=Path(args.aliases),
        manifest_schema_path=Path(args.manifest_schema),
        audit_schema_path=Path(args.audit_schema),
        static_dir=static_dir,
        enable_cors_dev=args.cors_dev,
    )
    uvicorn.run(
        app, host=args.host, port=args.port,
        log_level=args.log_level,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
