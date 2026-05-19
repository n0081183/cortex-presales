"""`cortex verify` CLI.

Reads `<workspace>/active.txt` to pick the active bundle and runs
one or more requirement inputs against the resulting VerifyEngine.
The factory stays alive across all --input arguments in one
invocation, so a batch of N verifies pays exactly one bundle-load
cost.

Output is one JSON object per --input on stdout (JSONL), so the
caller can pipe to `jq` or a dashboard ingestor without parsing
multi-line blobs.

Exit codes:
    0   one or more verifies completed (even if a verdict was
        inconclusive or DC review was required)
    2   workspace doesn't have an active.txt OR the file points
        at a non-existent bundle (the engine couldn't load)
    3   the active bundle loaded but a specific verify raised
        unexpectedly; stderr carries the exception repr

The exit-code split reflects what an operator actually wants:
"system is broken" (2) is distinct from "system worked but the
answer was inconclusive" (which is still 0, because the engine
ran successfully — the requirement just didn't have evidence).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Iterable

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.ontology import load_ontology

from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

# cortex_sync imports cortex_pipeline; to avoid a static cycle we
# import VerifyEngineFactory + Workspace lazily inside the function
# that uses them. The pipeline package's pyproject deliberately does
# NOT list cortex_sync as a dependency — this is a wiring file that
# expects cortex_sync to be installed at the same site (which it is
# in any real deployment, since SYNC produces the bundles the CLI
# reads).


log = logging.getLogger(__name__)


# ─── Path helpers (single source of truth) ────────────────────────


def _repo_root_from_here() -> Path:
    """Repo root resolved relative to this file.

    packages/pipeline/src/cortex_pipeline/cli.py → parents[4] = repo root.
    parents[0] = cortex_pipeline/, [1] = src/, [2] = pipeline/, [3] =
    packages/, [4] = repo root.
    """
    return Path(__file__).resolve().parents[4]


def _default_paths():
    repo = _repo_root_from_here()
    return {
        "manifest_schema": repo / "packages/corpus/src/cortex_corpus/"
                                  "schema/manifest.sql",
        "audit_schema":   repo / "packages/audit/src/cortex_audit/"
                                  "schema/audit.sql",
        "ontology":       repo / "corpus/ontology/cortex.yaml",
        "aliases":        repo / "corpus/aliases.yaml",
    }


# ─── Engine setup ─────────────────────────────────────────────────


class _FactoryBuildError(Exception):
    """Raised by _build_factory when the workspace can't yield a
    usable engine. main() catches this and returns exit code 2 so
    library-style callers (tests) don't see a SystemExit."""


def _build_factory(args):
    """Construct a VerifyEngineFactory pointed at args.workspace.

    Raises _FactoryBuildError if the workspace exists but has no
    active bundle. The caller (main) maps that to exit code 2.
    """
    # Lazy imports — see header comment about the dependency direction.
    from cortex_sync.factory import VerifyEngineFactory
    from cortex_sync.workspace import Workspace

    defaults = _default_paths()
    workspace = Workspace.at(args.workspace)
    audit_path = workspace.root / ".verify-audit.sqlite"
    audit = AuditWriter.open(
        audit_path, Path(args.audit_schema or defaults["audit_schema"]),
    )
    factory = VerifyEngineFactory(
        workspace=workspace,
        ontology=load_ontology(Path(args.ontology or defaults["ontology"])),
        aliases=load_aliases(Path(args.aliases or defaults["aliases"])),
        audit=audit,
        manifest_schema_path=Path(
            args.manifest_schema or defaults["manifest_schema"]
        ),
        verify_config=VerifyConfig(),
    )
    # Eagerly attempt a load so a misconfigured workspace fails
    # before we read any --input. The factory raises RuntimeError
    # "no active bundle" when active.txt is missing or stale; we
    # translate that to _FactoryBuildError which main() maps to 2.
    try:
        factory.get_engine()
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        active = workspace.active_marker
        if not active.exists():
            print(
                f"hint: workspace {workspace.root} has no active bundle. "
                f"Run `cortex sync run <source_id>` then "
                f"`cortex sync switch <bundle_id>`.",
                file=sys.stderr,
            )
        else:
            bundle_id = active.read_text(encoding="utf-8").strip()
            print(
                f"hint: active.txt points at {bundle_id!r} but the "
                f"bundle dir is missing. Re-import the artifact or "
                f"`cortex sync rollback`.",
                file=sys.stderr,
            )
        raise _FactoryBuildError(str(e)) from e
    return factory


def _iter_inputs(args) -> Iterable[str]:
    """Yield input strings in the order they were supplied.

    --input may be repeated; --input-file reads one input per line
    (blank lines + lines starting with '#' are skipped). When both
    are present, --input values come first, then --input-file lines.
    """
    for s in args.input or []:
        yield s
    for path in args.input_file or []:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                yield line


# ─── Output ───────────────────────────────────────────────────────


def _render_jsonl(factory, input_text: str, args) -> dict:
    """Run one verify and return the JSONL record (dict form).

    Reuses the same VerifyEngineFactory instance: the second and
    subsequent calls hit the mtime cache and skip the bundle load.
    """
    engine = factory.get_engine()
    out = engine.verify(
        input_text=input_text,
        language=args.language,  # type: ignore[arg-type]
        product_scope=args.product,
    )
    result = out.result
    return {
        "bundle_id": factory.current_bundle_id(),
        "input_text": input_text,
        "language": args.language,
        "product_scope": args.product,
        "run_id": result.run_id,
        "overall_support_kind": result.overall_support_kind,
        "overall_confidence": round(result.overall_confidence, 4),
        "requires_dc_review": result.requires_dc_review,
        "per_product": [
            {
                "product_id": p.product_id,
                "support_kind": p.support_kind,
                "confidence": round(p.confidence, 4),
                "citation_count": len(p.citations),
            }
            for p in result.per_product
        ],
        "completed_at": (
            result.completed_at.isoformat()
            if result.completed_at else None
        ),
    }


# ─── Entry point ──────────────────────────────────────────────────


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cortex verify")
    parser.add_argument(
        "--workspace", default=os.environ.get(
            "CORTEX_SYNC_WORKSPACE", "./sync_workspace",
        ),
        help="Workspace containing active.txt + bundles/.",
    )
    parser.add_argument(
        "--input", action="append",
        help="A requirement/question to verify. Repeatable.",
    )
    parser.add_argument(
        "--input-file", action="append",
        help="File with one input per line (blank lines + # comments "
             "ignored). Repeatable.",
    )
    parser.add_argument(
        "--product", action="append",
        help="Product scope for the verify. Repeatable. Default: xsiam.",
    )
    parser.add_argument(
        "--language", default="en", choices=["en", "pl"],
        help="Input language (default: en).",
    )
    parser.add_argument(
        "--manifest-schema", default=None,
        help="Override manifest.sql path.",
    )
    parser.add_argument(
        "--audit-schema", default=None,
        help="Override audit.sql path.",
    )
    parser.add_argument(
        "--ontology", default=None,
        help="Override ontology YAML path.",
    )
    parser.add_argument(
        "--aliases", default=None,
        help="Override aliases YAML path.",
    )
    parser.add_argument(
        "--pretty", action="store_true",
        help="Pretty-print JSON (indented). Default is one compact "
             "JSON object per line (JSONL).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.input and not args.input_file:
        print(
            "error: at least one --input or --input-file is required",
            file=sys.stderr,
        )
        return 2
    if not args.product:
        args.product = ["xsiam"]

    try:
        factory = _build_factory(args)
    except _FactoryBuildError:
        return 2

    any_input = False
    had_input_failure = False
    for input_text in _iter_inputs(args):
        any_input = True
        try:
            record = _render_jsonl(factory, input_text, args)
        except Exception as e:  # noqa: BLE001
            log.exception("verify raised for input %r", input_text)
            had_input_failure = True
            err = {
                "input_text": input_text,
                "error": repr(e),
                "bundle_id": factory.current_bundle_id(),
            }
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue
        if args.pretty:
            sys.stdout.write(json.dumps(record, indent=2) + "\n")
        else:
            sys.stdout.write(json.dumps(record) + "\n")
        sys.stdout.flush()

    if not any_input:
        print("error: --input-file was empty", file=sys.stderr)
        return 2
    return 3 if had_input_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
