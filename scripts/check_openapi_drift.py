#!/usr/bin/env python3
"""CI guard against OpenAPI ↔ generated-types drift.

Re-runs the OpenAPI export against a tmpfile and unified-diffs it
against the committed ``packages/web/frontend/openapi.json``. Exits
0 on match, 1 on drift (prints the diff so reviewers can see what
changed).

Pair with the npm-side check::

    cd packages/web/frontend && npm run check:drift

which does the same for the generated TS file. CI should run both.
The two-file approach catches a subtle failure mode: a developer
who regenerates the TS but forgets to commit the JSON, or vice
versa — both would slip past a single-file check.

Pre-commit hook variant (suggested for local dev)::

    .git/hooks/pre-commit:
        #!/usr/bin/env bash
        set -e
        python scripts/check_openapi_drift.py
        (cd packages/web/frontend && npm run check:drift)

Why this matters
----------------
OpenAPI codegen (Wave N) replaced hand-mirrored TS types with
``types.generated.ts``. The drift guard makes the contract real:
schema change without regeneration = CI fail.
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
import tempfile
from pathlib import Path

# Add the scripts dir to sys.path so `export_openapi` can be imported
# even when this script is invoked from outside the repo root.
_SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_SCRIPTS_DIR))
from export_openapi import export_openapi  # type: ignore[import-not-found]  # noqa: E402,E501


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--committed",
        type=Path,
        default=(
            Path(__file__).resolve().parents[1]
            / "packages/web/frontend/openapi.json"
        ),
        help="Path to the committed openapi.json snapshot.",
    )
    args = parser.parse_args(argv)

    if not args.committed.exists():
        print(
            f"ERROR: committed snapshot not found at {args.committed}",
            file=sys.stderr,
        )
        return 2

    with tempfile.NamedTemporaryFile(
        prefix="cortex-openapi-fresh-",
        suffix=".json", mode="w+",
        delete=False,
    ) as tmp:
        fresh_path = Path(tmp.name)

    try:
        export_openapi(fresh_path)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: failed to re-export openapi.json: {exc!r}",
              file=sys.stderr)
        return 2

    # Compare canonicalized JSON (round-trip through json.dumps with
    # the same options the exporter uses). This avoids spurious diffs
    # from whitespace or key-order differences caused by editor tools.
    committed = _canonical(json.loads(args.committed.read_text()))
    fresh = _canonical(json.loads(fresh_path.read_text()))
    if committed == fresh:
        print(f"OK — {args.committed} matches a fresh export.")
        return 0

    diff = difflib.unified_diff(
        committed.splitlines(),
        fresh.splitlines(),
        fromfile=str(args.committed),
        tofile=str(fresh_path),
        lineterm="",
        n=3,
    )
    print(
        "DRIFT detected — the committed openapi.json does not match\n"
        "a fresh export. Regenerate and commit:\n\n"
        "    python scripts/export_openapi.py\n"
        "    cd packages/web/frontend && npm run generate:types\n"
        "\n--- diff ---",
        file=sys.stderr,
    )
    print("\n".join(diff), file=sys.stderr)
    return 1


def _canonical(obj: object) -> str:
    """Stable string form. Matches the exporter's `sort_keys=True`."""
    return json.dumps(obj, indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    sys.exit(main())
