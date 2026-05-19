"""Generate both PL and EN example outputs for cortex_generate.

Produces:
  packages/generate/docs/examples/generate_en.md  (English, alt mode)
  packages/generate/docs/examples/generate_pl.md  (Polish, single product)

Runs against a synthesized in-memory corpus with both XSIAM and XDR
evidence so the demo grades a mix of strong/moderate/weak.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.categories import load_categories
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import load_ontology
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow
from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

from cortex_generate import (
    AlternativeOption, GenerateEngine, GenerateRequest, GenerateStore,
    KeywordEnricher, VerifyAdapter, render_markdown,
)

REPO = Path(__file__).resolve().parents[4]
OUT = REPO / "packages/generate/docs/examples"
OUT.mkdir(parents=True, exist_ok=True)


def _seed_corpus(td: Path):
    """Build a synthesized indexed corpus and return (engine, manifest)."""
    ontology = load_ontology(REPO / "corpus/ontology/cortex.yaml")
    aliases = load_aliases(REPO / "corpus/aliases.yaml")
    catalog = load_categories(
        REPO / "corpus/categories/rfp_categories.yaml",
    )
    manifest = ManifestStore.open(
        td / "m.sqlite",
        REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql",
    )
    audit = AuditWriter.open(
        td / "a.sqlite",
        REPO / "packages/audit/src/cortex_audit/schema/audit.sql",
    )

    for pid, pub, lang in (
        ("xsiam", "xsiam_overview", "en"),
        ("xsiam", "xsiam_overview_pl", "pl"),
        ("xdr", "xdr_overview", "en"),
        ("xdr", "xdr_overview_pl", "pl"),
        ("xsoar", "xsoar_overview", "en"),
        ("xsoar", "xsoar_overview_pl", "pl"),
        ("cortex_cloud", "cloud_overview", "en"),
        ("cortex_cloud", "cloud_overview_pl", "pl"),
    ):
        manifest.upsert_document(DocumentRecord(
            publication_id=pub, product_id=pid, title=f"{pid} overview",
            source_url=f"https://docs-cortex.paloaltonetworks.com/r/{pub}",
            local_path=f"{pid}.html", state="indexed",
            last_synced_at=utcnow(),
        ))

    chunks_meta = [
        # XSIAM EN — each chunk emphasises ONE support kind to avoid
        # competing-claim hedging in the calibrator.
        ("xsiam_overview", "xsiam", "en",
         "Cortex XSIAM natively provides UEBA out of the box."),
        ("xsiam_overview", "xsiam", "en",
         "The XSIAM platform includes SOAR module playbooks bundled "
         "in the standard subscription."),
        ("xsiam_overview", "xsiam", "en",
         "UEBA in Cortex XSIAM applies behavioral analytics to detect "
         "anomalous user behavior."),
        ("xsiam_overview", "xsiam", "en",
         "Cortex XSIAM provides XDR Pro analytics natively, built in to "
         "the platform."),
        ("xsiam_overview", "xsiam", "en",
         "Cortex XSIAM endpoint security supports XDR Pro out of the box."),
        # XSIAM PL — same shape, clean signals
        ("xsiam_overview_pl", "xsiam", "pl",
         "Cortex XSIAM natywnie zapewnia UEBA gotową do użycia."),
        ("xsiam_overview_pl", "xsiam", "pl",
         "Platforma XSIAM zawiera moduł SOAR w pakiecie standardowym."),
        ("xsiam_overview_pl", "xsiam", "pl",
         "UEBA w Cortex XSIAM wykrywa nietypowe zachowania użytkowników "
         "poprzez analitykę behawioralną."),
        ("xsiam_overview_pl", "xsiam", "pl",
         "Cortex XSIAM natywnie zapewnia analitykę XDR Pro, wbudowaną "
         "w platformę."),
        ("xsiam_overview_pl", "xsiam", "pl",
         "XDR Pro w Cortex XSIAM zapewnia analitykę, UEBA i tożsamość "
         "od ręki."),
        # XDR EN
        ("xdr_overview", "xdr", "en",
         "Cortex XDR Prevent delivers NGAV and EDR via a single "
         "endpoint agent."),
        ("xdr_overview", "xdr", "en",
         "Cortex XDR Pro adds analytics and UEBA on top of XDR Prevent."),
        # XDR PL
        ("xdr_overview_pl", "xdr", "pl",
         "Cortex XDR Prevent zapewnia NGAV i EDR poprzez jednego agenta."),
        # XSOAR EN
        ("xsoar_overview", "xsoar", "en",
         "Cortex XSOAR provides the SOAR module standalone for "
         "incident response automation."),
        # Cortex Cloud EN
        ("cloud_overview", "cortex_cloud", "en",
         "Cortex Cloud provides cloud posture management for AWS, "
         "Azure and GCP via a unified console."),
        ("cloud_overview", "cortex_cloud", "en",
         "Cortex Cloud delivers cloud runtime security across "
         "Kubernetes and serverless workloads."),
        # Cortex Cloud PL
        ("cloud_overview_pl", "cortex_cloud", "pl",
         "Cortex Cloud zapewnia zarządzanie postawą bezpieczeństwa "
         "w chmurze dla AWS, Azure i GCP z jednej konsoli."),
    ]
    chunks = []
    for i, (pub, pid, lang, text) in enumerate(chunks_meta):
        chunks.append(Chunk(
            chunk_id=Chunk.compute_id(
                publication_id=pub, topic_id=f"t{i}",
                char_offset_start=i * 1000,
                char_offset_end=i * 1000 + len(text), text=text,
            ),
            publication_id=pub, topic_id=f"t{i}", product_id=pid,
            source_url=f"https://docs-cortex.paloaltonetworks.com/r/{pub}",
            language=lang, text=text,
            char_offset_start=i * 1000,
            char_offset_end=i * 1000 + len(text),
            content_sha256=Chunk.compute_content_sha(text),
            created_at=utcnow(),
            breadcrumb=[f"Cortex {pid.upper()}"],
        ))
    manifest.upsert_chunks(chunks)
    idx = InMemoryIndex()
    idx.index(chunks)

    verify_engine = VerifyEngine(
        ontology=ontology, aliases=aliases,
        dense=InMemoryDense(idx=idx), lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(), manifest=manifest, audit=audit,
        config=VerifyConfig(),
    )
    engine = GenerateEngine(
        ontology=ontology, catalog=catalog, manifest=manifest,
        verify_adapter=VerifyAdapter(engine=verify_engine),
        enricher=KeywordEnricher(),
    )
    return engine


def example_en(engine: GenerateEngine) -> str:
    req = GenerateRequest(
        functional_description=(
            "SOC modernization for a mid-size bank. The customer is "
            "consolidating SIEM, SOAR and endpoint protection onto a "
            "single platform with UEBA and behavioral risk scoring. "
            "Roughly 5000 endpoints, three-region cloud footprint."
        ),
        product_selection_mode="explicit",
        products=["xsiam", "xdr"],
        categories=[
            "siem_capabilities", "soar_automation",
            "analytics_ueba", "endpoint_protection",
        ],
        custom_categories=["multi-tenant deployment", "FedRAMP compliance"],
        n_requirements=8,
        language="en",
        enable_internet_enrichment=True,
        alternative_options=[
            AlternativeOption(
                id="xsiam_standalone",
                label="XSIAM standalone",
                products=["xsiam"],
            ),
            AlternativeOption(
                id="xdr_xsoar_bundle",
                label="XDR + XSOAR bundle",
                products=["xdr", "xsoar"],
            ),
        ],
    )
    return render_markdown(engine.run(req))


def example_pl(engine: GenerateEngine) -> str:
    req = GenerateRequest(
        functional_description=(
            "Modernizacja SOC w średnim banku. Klient konsoliduje SIEM, "
            "SOAR i ochronę stacji końcowych na jednej platformie z "
            "UEBA. Ok. 3000 stacji, trzy regiony chmurowe."
        ),
        product_selection_mode="explicit",
        products=["xsiam", "cortex_cloud"],
        categories=[
            "siem_capabilities", "soar_automation",
            "cloud_security",
        ],
        n_requirements=6,
        language="pl",
    )
    return render_markdown(engine.run(req))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as td:
        engine = _seed_corpus(Path(td))
        en_md = example_en(engine)
        pl_md = example_pl(engine)
    (OUT / "generate_en.md").write_text(en_md, encoding="utf-8")
    (OUT / "generate_pl.md").write_text(pl_md, encoding="utf-8")
    print(f"wrote {OUT / 'generate_en.md'} ({len(en_md)} bytes)")
    print(f"wrote {OUT / 'generate_pl.md'} ({len(pl_md)} bytes)")
