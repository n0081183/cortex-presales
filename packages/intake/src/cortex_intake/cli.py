"""CLI for BATCH mode.

Subcommands:

  extract     parse a PDF/DOCX, classify requirements, create a Batch
  list        list batches in the store
  preview     dump the requirements of a batch (machine + human view)
  edit        update text / classification / excluded for one requirement
  run         run every (technical, non-excluded) requirement through
              the VerifyEngine and persist results
  export      render the Markdown report and write to disk

The CLI keeps a single SQLite store path (default
`./batch_store.sqlite`); pass `--store path/to/store.sqlite` to
override.

This module is invoked as `python -m cortex_intake.cli` or via
`apps/cli` later. It uses argparse, not typer, to stay dep-free at
the package level.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from cortex_intake.batch import aggregate, run_batch
from cortex_intake.docx_parser import parse_docx
from cortex_intake.export import export_markdown
from cortex_intake.ir import RequirementKind
from cortex_intake.pdf import parse_pdf
from cortex_intake.persistence import BatchStore
from cortex_intake.segment import extract_requirements


DEFAULT_STORE_PATH = Path("./batch_store.sqlite")


def cmd_extract(args: argparse.Namespace) -> int:
    source = Path(args.path)
    if not source.exists():
        print(f"error: file not found: {source}", file=sys.stderr)
        return 2
    if source.suffix.lower() == ".pdf":
        parsed = parse_pdf(source)
    elif source.suffix.lower() == ".docx":
        parsed = parse_docx(source)
    else:
        print(f"error: unsupported extension {source.suffix!r} "
              f"(expected .pdf or .docx)", file=sys.stderr)
        return 2

    requirements = extract_requirements(parsed, language=args.language)

    with BatchStore.open(args.store) as store:
        batch_id = store.create_batch(parsed, requirements)
    print(f"batch_id: {batch_id}")
    print(f"document_id: {parsed.document_id}")
    print(f"blocks: {len(parsed.blocks)}")
    print(f"requirements: {len(requirements)}")
    by_kind: dict[str, int] = {}
    for r in requirements:
        by_kind[r.classification] = by_kind.get(r.classification, 0) + 1
    for k, v in by_kind.items():
        print(f"  {k}: {v}")
    if parsed.warnings:
        print(f"warnings: {len(parsed.warnings)}")
        for w in parsed.warnings[:5]:
            print(f"  - {w}")
        if len(parsed.warnings) > 5:
            print(f"  ... and {len(parsed.warnings) - 5} more")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    with BatchStore.open(args.store) as store:
        for b in store.list_batches():
            print(f"{b.batch_id}  {b.status:<10} {b.source_format:<5} "
                  f"{b.source_filename}")
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    with BatchStore.open(args.store) as store:
        summary = store.get_batch(args.batch_id)
        if summary is None:
            print(f"error: batch not found: {args.batch_id}", file=sys.stderr)
            return 2
        if args.json:
            reqs = [
                r.model_dump(mode="json")
                for r in store.list_requirements(args.batch_id)
            ]
            print(json.dumps({"batch_id": args.batch_id,
                              "requirements": reqs}, indent=2))
            return 0
        print(f"batch: {summary.batch_id}  ({summary.status})")
        print(f"source: {summary.source_filename}  "
              f"format={summary.source_format}")
        print()
        for i, r in enumerate(store.list_requirements(args.batch_id), start=1):
            mark = {"technical": "[T]", "non_technical": "[N]",
                    "metadata": "[M]"}[r.classification]
            exclude = " (excluded)" if r.user_excluded else ""
            edited = " (edited)" if r.user_edited else ""
            split = " (split)" if r.is_compound_split else ""
            page = (f"p{r.source.page}" if r.source.page is not None
                    else f"#{r.source.paragraph_index}")
            section = (r.source.section_path[-1]
                       if r.source.section_path else "(root)")
            print(f"  {i:>3}. {mark} {page:<5} {section[:30]:<30}"
                  f"{exclude}{edited}{split}")
            print(f"        {r.text}")
            print(f"        id={r.requirement_id}  conf={r.classification_confidence:.2f}")
        if not store.list_requirements(args.batch_id):
            print("  (no requirements)")
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    with BatchStore.open(args.store) as store:
        req = store.get_requirement(args.requirement_id)
        if req is None:
            print(f"error: requirement not found: {args.requirement_id}",
                  file=sys.stderr)
            return 2
        if args.text is not None:
            store.update_requirement_text(args.requirement_id, args.text)
            print(f"updated text")
        if args.classification is not None:
            kind: RequirementKind = args.classification  # type: ignore[assignment]
            store.update_requirement_classification(args.requirement_id, kind)
            print(f"updated classification -> {kind}")
        if args.exclude is not None:
            store.set_excluded(args.requirement_id, args.exclude)
            print(f"excluded={args.exclude}")
        if not any([args.text, args.classification, args.exclude is not None]):
            print("error: nothing to update; pass --text / --classification / "
                  "--exclude / --include", file=sys.stderr)
            return 2
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    # Building a VerifyEngine requires an ontology + aliases + index
    # + manifest. For CLI ergonomics, we point at the canonical
    # locations under the repo root. Production callers will inject
    # their own engine via the Python API.
    from cortex_audit.writer import AuditWriter
    from cortex_corpus.aliases import load_aliases
    from cortex_corpus.manifest import ManifestStore
    from cortex_corpus.ontology import load_ontology
    from cortex_indexstore.inmemory import (
        InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
    )
    from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

    repo_root = Path(__file__).resolve().parents[4]
    ontology = load_ontology(repo_root / "corpus" / "ontology" / "cortex.yaml")
    aliases = load_aliases(repo_root / "corpus" / "aliases.yaml")
    manifest_sql = (
        repo_root / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
    )
    audit_sql = repo_root / "packages/audit/src/cortex_audit/schema/audit.sql"

    # The CLI assumes the caller has pre-populated the manifest /
    # index. For an empty manifest the run produces inconclusive
    # verdicts (correct behaviour).
    with tempfile.TemporaryDirectory() as td:
        td_root = Path(td)
        # Use the same manifest the user pointed at, or a scratch one.
        manifest_path = (
            Path(args.manifest) if args.manifest
            else td_root / "manifest.sqlite"
        )
        audit_path = td_root / "audit.sqlite"
        manifest = ManifestStore.open(manifest_path, manifest_sql)
        audit = AuditWriter.open(audit_path, audit_sql)
        chunks = manifest.iter_chunks()
        idx = InMemoryIndex()
        if chunks:
            idx.index(chunks)
        engine = VerifyEngine(
            ontology=ontology, aliases=aliases,
            dense=InMemoryDense(idx=idx), lexical=InMemoryLexical(idx=idx),
            reranker=KeywordReranker(),
            manifest=manifest, audit=audit, config=VerifyConfig(),
        )

        def progress(i: int, n: int, _rid: str) -> None:
            print(f"  [{i}/{n}]")

        with BatchStore.open(args.store) as store:
            agg = run_batch(store, args.batch_id, engine, progress=progress)
        print()
        print(f"  total: {agg.total}")
        for k, n in sorted(agg.by_kind.items(), key=lambda kv: -kv[1]):
            print(f"  {k:<14} {n}")
        if agg.by_inconclusive_reason:
            print()
            print("  Inconclusive reasons:")
            for r, n in sorted(agg.by_inconclusive_reason.items(),
                               key=lambda kv: -kv[1]):
                print(f"    {r:<20} {n}")
        print()
        print(f"  Cortex DC review needed: {agg.requires_dc_review_count} / {agg.total}")
        print(f"  Mean decisive confidence: {agg.avg_confidence_decisive:.3f}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    out = Path(args.out)
    with BatchStore.open(args.store) as store:
        if args.format == "compact":
            from cortex_intake.export import export_markdown_compact
            result = export_markdown_compact(store, args.batch_id, out)
        else:
            result = export_markdown(store, args.batch_id, out)
    print(f"wrote {result}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cortex-intake", description=__doc__)
    parser.add_argument(
        "--store", type=Path, default=DEFAULT_STORE_PATH,
        help="Path to batch_store.sqlite (default: ./batch_store.sqlite)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("extract", help="parse a doc and create a batch")
    sp.add_argument("path", type=Path, help="path to .pdf or .docx")
    sp.add_argument("--language", choices=("en", "pl"), default="en")
    sp.set_defaults(fn=cmd_extract)

    sp = sub.add_parser("list", help="list batches")
    sp.set_defaults(fn=cmd_list)

    sp = sub.add_parser("preview", help="dump requirements of a batch")
    sp.add_argument("batch_id")
    sp.add_argument("--json", action="store_true",
                    help="emit JSON instead of human-readable table")
    sp.set_defaults(fn=cmd_preview)

    sp = sub.add_parser("edit", help="update a requirement")
    sp.add_argument("requirement_id")
    sp.add_argument("--text", help="new requirement text")
    sp.add_argument(
        "--classification",
        choices=("technical", "non_technical", "metadata"),
        help="override the classification",
    )
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--exclude", dest="exclude", action="store_const",
                   const=True, help="exclude from batch run")
    g.add_argument("--include", dest="exclude", action="store_const",
                   const=False, help="include in batch run")
    sp.set_defaults(fn=cmd_edit, exclude=None)

    sp = sub.add_parser("run", help="verify every technical requirement")
    sp.add_argument("batch_id")
    sp.add_argument("--manifest", type=Path, default=None,
                    help="path to a pre-populated manifest.sqlite")
    sp.set_defaults(fn=cmd_run)

    sp = sub.add_parser("export", help="render the Markdown report")
    sp.add_argument("batch_id")
    sp.add_argument("out", type=Path, help="output .md path")
    sp.add_argument(
        "--format", choices=("full", "compact"), default="full",
        help=(
            "Output layout. 'full' is the section-breadcrumb report "
            "(default). 'compact' is the numbered web-style export "
            "that pastes cleanly into Word."
        ),
    )
    sp.set_defaults(fn=cmd_export)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
