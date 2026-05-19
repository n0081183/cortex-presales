"""CLI for the GENERATE flow.

Usage examples
==============

  python -m cortex_generate.cli run \\
      --description "SOC modernization for mid-size bank" \\
      --products xsiam xdr \\
      --categories siem_capabilities soar_automation \\
      --n 10 --language en \\
      --manifest /path/to/manifest.sqlite \\
      --output report.md \\
      --persist runs.sqlite

  python -m cortex_generate.cli run \\
      --description "Modernizacja SOC w średnim banku" \\
      --auto-products \\
      --n 8 --language pl \\
      --output raport.md

  python -m cortex_generate.cli run \\
      --description "Endpoint protection refresh" \\
      --auto-products --n 6 \\
      --alt-option "xsiam_standard:xsiam" \\
      --alt-option "xdr_only:xdr" \\
      --output alt.md
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cortex_corpus.aliases import load_aliases
from cortex_corpus.categories import load_categories
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import load_ontology
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)

from cortex_generate.enrichment import KeywordEnricher, NoOpEnricher
from cortex_generate.export import render_markdown
from cortex_generate.ir import AlternativeOption, GenerateRequest
from cortex_generate.orchestrator import GenerateEngine
from cortex_generate.persistence import GenerateStore
from cortex_generate.validate import VerifyAdapter


def _parse_option(spec: str) -> AlternativeOption:
    """Parse "label:prod1,prod2,...". The label doubles as the id
    (lowercased, underscored) when no separate id is needed."""
    if ":" not in spec:
        raise ValueError(f"--alt-option missing colon: {spec!r}")
    label, prods = spec.split(":", 1)
    label = label.strip()
    products = [p.strip() for p in prods.split(",") if p.strip()]
    if not products:
        raise ValueError(f"--alt-option has no products: {spec!r}")
    opt_id = label.lower().replace(" ", "_").replace("-", "_")
    return AlternativeOption(id=opt_id, label=label, products=products)


def _build_engine(args: argparse.Namespace) -> GenerateEngine:
    repo_root = Path(__file__).resolve().parents[4]
    ontology_path = (
        Path(args.ontology)
        if args.ontology
        else repo_root / "corpus/ontology/cortex.yaml"
    )
    aliases_path = (
        Path(args.aliases)
        if args.aliases
        else repo_root / "corpus/aliases.yaml"
    )
    categories_path = (
        Path(args.categories_yaml)
        if args.categories_yaml
        else repo_root / "corpus/categories/rfp_categories.yaml"
    )
    manifest_schema = (
        repo_root
        / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
    )

    ontology = load_ontology(ontology_path)
    aliases = load_aliases(aliases_path)
    catalog = load_categories(categories_path)
    manifest = ManifestStore.open(Path(args.manifest), manifest_schema)

    # Build a VERIFY engine for the round-trip grounding check.
    from cortex_audit.writer import AuditWriter
    from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

    audit_schema = (
        repo_root / "packages/audit/src/cortex_audit/schema/audit.sql"
    )
    audit_path = Path(args.audit) if args.audit else None
    if audit_path:
        audit = AuditWriter.open(audit_path, audit_schema)
    else:
        import tempfile
        td = tempfile.mkdtemp(prefix="generate_audit_")
        audit = AuditWriter.open(Path(td) / "audit.sqlite", audit_schema)

    chunks = list(manifest.iter_chunks())
    idx = InMemoryIndex()
    idx.index(chunks)
    engine = VerifyEngine(
        ontology=ontology,
        aliases=aliases,
        dense=InMemoryDense(idx=idx),
        lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(),
        manifest=manifest,
        audit=audit,
        config=VerifyConfig(),
    )
    adapter = VerifyAdapter(engine=engine)

    enricher = KeywordEnricher() if args.enrich else NoOpEnricher()

    return GenerateEngine(
        ontology=ontology,
        catalog=catalog,
        manifest=manifest,
        verify_adapter=adapter,
        enricher=enricher,
    )


def _request_from_yaml(path: Path) -> GenerateRequest:
    """Load a saved GenerateRequest from YAML.

    The YAML shape mirrors GenerateRequest 1:1 — Pydantic validation
    catches typos and unknown keys via `extra="forbid"`. This lets
    RFP teams version-control their generation prompts and re-run
    them deterministically.

    Example:
        functional_description: "SOC modernization for mid-size bank."
        product_selection_mode: explicit
        products: [xsiam, xdr]
        categories: [siem_capabilities, soar_automation]
        custom_categories: [FedRAMP compliance]
        n_requirements: 8
        language: en
        enable_internet_enrichment: false
        alternative_options:
          - id: xsiam_standalone
            label: XSIAM standalone
            products: [xsiam]
          - id: xdr_xsoar_bundle
            label: XDR + XSOAR bundle
            products: [xdr, xsoar]
    """
    import yaml as _yaml
    raw = _yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"config file must be a YAML mapping: {path}")
    return GenerateRequest.model_validate(raw)


def _persist_config_alongside(
    store_path: Path, run_id: str, request: GenerateRequest,
) -> None:
    """Drop a sibling YAML next to the persistence store so the exact
    request that produced a run is on-disk for replay."""
    config_dir = store_path.parent / "configs"
    config_dir.mkdir(parents=True, exist_ok=True)
    out = config_dir / f"{run_id}.yaml"
    import yaml as _yaml
    out.write_text(
        _yaml.safe_dump(
            request.model_dump(mode="json"),
            sort_keys=False, allow_unicode=True,
        ),
        encoding="utf-8",
    )


def _cmd_run(args: argparse.Namespace) -> int:
    engine = _build_engine(args)

    # Build the request EITHER from --config YAML or from CLI flags.
    if args.config:
        request = _request_from_yaml(Path(args.config))
    else:
        products = list(args.products or [])
        selection_mode = "auto" if args.auto_products else "explicit"
        alt_options = [_parse_option(s) for s in (args.alt_option or [])]
        request = GenerateRequest(
            functional_description=args.description,
            product_selection_mode=selection_mode,
            products=products,
            categories=list(args.categories or []),
            custom_categories=list(args.custom_categories or []),
            n_requirements=args.n,
            language=args.language,
            style_instructions=args.style,
            enable_internet_enrichment=args.enrich,
            alternative_options=alt_options,
        )

    result = engine.run(request)

    md = render_markdown(result)
    if args.output:
        Path(args.output).write_text(md, encoding="utf-8")
        print(f"wrote {args.output} ({len(md)} chars)")
    else:
        print(md)

    if args.persist:
        persist_path = Path(args.persist)
        with GenerateStore.open(persist_path) as store:
            store.insert(result)
        # Drop the exact request alongside for replay-fidelity.
        _persist_config_alongside(persist_path, result.run_id, request)
        print(f"persisted run {result.run_id} → {args.persist}")
        print(f"config saved → {persist_path.parent / 'configs' / (result.run_id + '.yaml')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cortex_generate",
        description="Generate RFP-ready requirements grounded in local docs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Run the generation pipeline.")
    run.add_argument("--config", default=None,
                     help=("Path to a YAML file containing the full "
                           "GenerateRequest. When set, all other "
                           "request-shape flags are ignored."))
    run.add_argument("--description", default=None,
                     help="Functional description (required without --config).")
    grp_prod = run.add_mutually_exclusive_group()
    grp_prod.add_argument("--products", nargs="+",
                          help="Explicit product IDs (e.g. xsiam xdr).")
    grp_prod.add_argument("--auto-products", action="store_true",
                          help="Auto-pick products from --description.")
    run.add_argument("--categories", nargs="+",
                     help="Category IDs to draw requirements from.")
    run.add_argument("--custom-categories", nargs="+",
                     help="Free-text category labels (mark unevidenced).")
    run.add_argument("--n", type=int, default=10,
                     help="Number of requirements to generate.")
    run.add_argument("--language", choices=("en", "pl"), default="en")
    run.add_argument("--style", default=None,
                     help="Optional style instructions.")
    run.add_argument("--enrich", action="store_true",
                     help="Enable category enrichment (keyword-based offline).")
    run.add_argument("--alt-option", action="append",
                     help="Alternative option: 'label:prod1,prod2'. Repeat.")

    run.add_argument("--manifest", required=True,
                     help="Path to manifest.sqlite (chunks + bundles).")
    run.add_argument("--ontology", default=None,
                     help="Path to cortex.yaml (default: repo).")
    run.add_argument("--aliases", default=None,
                     help="Path to aliases.yaml (default: repo).")
    run.add_argument("--categories-yaml", default=None,
                     help="Path to rfp_categories.yaml (default: repo).")
    run.add_argument("--audit", default=None,
                     help="Path to audit.sqlite (default: temp).")

    run.add_argument("--output", default=None,
                     help="Write Markdown to this file (default: stdout).")
    run.add_argument("--persist", default=None,
                     help="SQLite path to persist this run.")

    args = parser.parse_args(argv)
    if args.command == "run":
        if args.config:
            # Config-mode: products + description come from YAML.
            return _cmd_run(args)
        if not args.description:
            print("error: --description is required (or use --config)",
                  file=sys.stderr)
            return 2
        if not args.products and not args.auto_products:
            print(
                "error: choose --products X Y OR --auto-products",
                file=sys.stderr,
            )
            return 2
        return _cmd_run(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
