#!/usr/bin/env python3
"""Export the FastAPI app's OpenAPI schema as JSON.

Why this exists:
  The frontend's TypeScript wire types used to be hand-mirrored from
  the Pydantic schemas in `cortex_web.schemas`. Drift between server
  and client was caught by tests but not by the type checker. We
  switched to `openapi-typescript` to generate the types directly
  from the OpenAPI schema — drift is now a build-time error.

Usage:
  python scripts/export_openapi.py [output_path]

  Output path defaults to `packages/web/frontend/openapi.json`.

This script doesn't need a real workspace — we build a minimal app
just to introspect its schema. Routes that require a workspace are
declared as usual; only their RUNTIME paths matter, and we never
call them.

CI should run this on every backend change and fail if the result
differs from the committed snapshot, then re-run `npm run
generate:types` and commit the result.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import mkdtemp


def export_openapi(output_path: Path) -> None:
    """Build the web app against a synthetic workspace and dump JSON."""
    # Lazy imports so the script can be invoked from anywhere.
    from cortex_sync.workspace import Workspace
    from cortex_web.api import build_app

    repo_root = Path(__file__).resolve().parents[1]
    # Synthetic workspace: only its `.root` is touched at build time,
    # so a tempdir is fine. No bundles, no sources.
    workspace = Workspace.at(Path(mkdtemp(prefix="cortex-openapi-")))

    app = build_app(
        workspace,
        ontology_path=repo_root / "corpus/ontology/cortex.yaml",
        aliases_path=repo_root / "corpus/aliases.yaml",
        manifest_schema_path=(
            repo_root / "packages/corpus/src/cortex_corpus/"
                        "schema/manifest.sql"
        ),
        audit_schema_path=(
            repo_root / "packages/audit/src/cortex_audit/"
                        "schema/audit.sql"
        ),
        static_dir=None,
        enable_cors_dev=False,
    )
    schema = app.openapi()
    # Sort keys to keep the diff stable across runs — otherwise
    # Python dict ordering can shuffle paths and confuse CI.
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(schema, f, indent=2, sort_keys=True)
        f.write("\n")
    print(f"wrote {output_path} ({output_path.stat().st_size} bytes)")


if __name__ == "__main__":
    out = (
        Path(sys.argv[1]) if len(sys.argv) > 1
        else Path(__file__).resolve().parents[1]
            / "packages/web/frontend/openapi.json"
    )
    export_openapi(out)
