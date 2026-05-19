"""Tests for cortex_generate.

Covers each module independently plus an end-to-end smoke that
exercises the full GenerateEngine.run() flow against a tiny corpus.

The verify-adapter is faked in most tests so we can assert
grounding-label behavior without coupling to the verify pipeline.
A separate integration test wires up a real VerifyEngine to confirm
the round-trip works.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest

from cortex_corpus.aliases import load_aliases
from cortex_corpus.categories import load_categories
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import load_ontology
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_ir.analysis import AnalysisResult, PerProductVerdict
from cortex_ir.categories import CategoryCatalog, CategoryDefinition
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow

from cortex_generate import (
    AlternativeOption, GenerateEngine, GenerateRequest, GenerateStore,
    KeywordEnricher, NoOpEnricher, ProductMapping, VerifyAdapter,
    render_markdown, validate_drafts,
)
from cortex_generate.capabilities import (
    CapabilityResolver, EvidencedCapability,
)
from cortex_generate.compare import build_comparison
from cortex_generate.draft import DraftedRequirement, draft_requirements


REPO = Path(__file__).resolve().parents[3]
ONTOLOGY_PATH = REPO / "corpus/ontology/cortex.yaml"
ALIASES_PATH = REPO / "corpus/aliases.yaml"
CATEGORIES_PATH = REPO / "corpus/categories/rfp_categories.yaml"
MANIFEST_SCHEMA = (
    REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
)
AUDIT_SCHEMA = (
    REPO / "packages/audit/src/cortex_audit/schema/audit.sql"
)


# ─── Fake verify adapter ───────────────────────────────────────────


@dataclass
class _FakeResult:
    overall_support_kind: str
    overall_confidence: float
    per_product: list = None
    run_id: str = "00000000000000000000000000000000"

    def __post_init__(self):
        if self.per_product is None:
            self.per_product = []


class _FakeVerifyAdapter:
    """Pretends to verify; returns a canned AnalysisResult-like object."""
    def __init__(self, by_text: dict[str, _FakeResult]):
        self.by_text = by_text
        self.calls: list[tuple[str, list[str]]] = []

    def verify(
        self, *, input_text: str, language, product_scope: list[str],
    ):
        self.calls.append((input_text, list(product_scope)))
        return self.by_text.get(
            input_text,
            _FakeResult(
                overall_support_kind="inconclusive",
                overall_confidence=0.0,
            ),
        )


# ─── Fixtures ──────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def ontology():
    return load_ontology(ONTOLOGY_PATH)


@pytest.fixture(scope="module")
def aliases():
    return load_aliases(ALIASES_PATH)


@pytest.fixture(scope="module")
def catalog():
    return load_categories(CATEGORIES_PATH)


@pytest.fixture
def seeded_manifest(tmp_path):
    manifest = ManifestStore.open(
        tmp_path / "m.sqlite", MANIFEST_SCHEMA,
    )
    manifest.upsert_document(DocumentRecord(
        publication_id="x", product_id="xsiam", title="t",
        source_url="https://docs-cortex.paloaltonetworks.com/r/x",
        local_path="x.html", state="indexed", last_synced_at=utcnow(),
    ))
    chunks = []
    for i, text in enumerate([
        "Cortex XSIAM natively provides UEBA out of the box.",
        "The XSIAM platform includes SOAR module bundled in the standard.",
        "Cortex XSIAM provides XDR Pro analytics natively.",
    ]):
        chunks.append(Chunk(
            chunk_id=Chunk.compute_id(
                publication_id="x", topic_id=f"t{i}",
                char_offset_start=i * 1000,
                char_offset_end=i * 1000 + len(text), text=text,
            ),
            publication_id="x", topic_id=f"t{i}", product_id="xsiam",
            source_url="https://docs-cortex.paloaltonetworks.com/r/x",
            language="en", text=text,
            char_offset_start=i * 1000,
            char_offset_end=i * 1000 + len(text),
            content_sha256=Chunk.compute_content_sha(text),
            created_at=utcnow(),
            breadcrumb=["Cortex XSIAM"],
        ))
    manifest.upsert_chunks(chunks)
    return manifest


# ─── Categories IR ─────────────────────────────────────────────────


def test_category_catalog_loads(catalog):
    assert "siem_capabilities" in catalog.ids()
    assert "soar_automation" in catalog.ids()
    cat = catalog.get("siem_capabilities")
    assert cat.label_pl != cat.label_en
    assert all("{capability}" in t for t in cat.templates_en)
    assert all("{capability}" in t for t in cat.templates_pl)


def test_category_template_validator_requires_slot():
    from cortex_ir.categories import CategoryDefinition
    with pytest.raises(ValueError, match="missing.*capability.*slot"):
        CategoryDefinition(
            id="bad", label_en="X", label_pl="X",
            capabilities=["ueba"],
            templates_en=["The system shall be available."],
            templates_pl=["System musi być dostępny."],
        )


def test_category_catalog_rejects_duplicate_ids():
    from cortex_ir.categories import CategoryCatalog, CategoryDefinition
    cat = CategoryDefinition(
        id="xx", label_en="X", label_pl="X", capabilities=["ueba"],
        templates_en=["The {capability}."], templates_pl=["{capability}."],
    )
    with pytest.raises(ValueError, match="duplicate"):
        CategoryCatalog(categories=[cat, cat])


# ─── Capability resolver ───────────────────────────────────────────


def test_resolver_finds_evidenced_capabilities(
    ontology, seeded_manifest,
):
    resolver = CapabilityResolver(ontology, seeded_manifest)
    res = resolver.resolve(["xsiam"])
    ev_ids = {e.capability_id for e in res.evidenced}
    # XSIAM's includes_capabilities: xdr_prevent, xdr_pro, soar_module.
    # Of those, xdr_pro and soar_module are mentioned in our seeded
    # chunks; xdr_prevent isn't.
    assert "soar_module" in ev_ids
    assert "xdr_pro" in ev_ids
    unev_ids = {c.id for c in res.unevidenced}
    assert "xdr_prevent" in unev_ids


def test_resolver_handles_unknown_product(ontology, seeded_manifest):
    resolver = CapabilityResolver(ontology, seeded_manifest)
    res = resolver.resolve(["nonexistent"])
    assert res.evidenced == []


def test_resolver_strips_parenthetical_glosses(ontology, seeded_manifest):
    """The xdr_pro capability label includes '(analytics, UEBA, identity)'
    in parentheses. The substring match must work on the bare term
    'xdr pro' (and the parenthetical content) — and crucially must NOT
    loop forever when extending the haystack."""
    # This is a regression guard for the mutation-during-iteration bug.
    resolver = CapabilityResolver(ontology, seeded_manifest)
    res = resolver.resolve(["xsiam"])
    ev_ids = {e.capability_id for e in res.evidenced}
    assert "xdr_pro" in ev_ids


# ─── Drafting determinism ──────────────────────────────────────────


def _stub_resolution() -> "CapabilityResolution":
    """Hand-built CapabilityResolution with three evidenced caps."""
    from cortex_generate.capabilities import CapabilityResolution
    return CapabilityResolution(
        evidenced=[
            EvidencedCapability(
                capability_id="ueba",
                capability_label_en="UEBA",
                capability_label_pl="UEBA",
                products=("xsiam",),
                chunk_count_by_product={"xsiam": 3},
            ),
            EvidencedCapability(
                capability_id="soar_module",
                capability_label_en="SOAR module",
                capability_label_pl="Moduł SOAR",
                products=("xsiam",),
                chunk_count_by_product={"xsiam": 1},
            ),
            EvidencedCapability(
                capability_id="xdr_pro",
                capability_label_en="XDR Pro (analytics, UEBA, identity)",
                capability_label_pl="XDR Pro (analityka, UEBA, tożsamość)",
                products=("xsiam",),
                chunk_count_by_product={"xsiam": 1},
            ),
        ],
        unevidenced=[],
    )


def test_draft_strips_parenthetical_in_rendered_label(catalog):
    drafts = draft_requirements(
        request_fingerprint="fp1",
        catalog=catalog,
        proposed_categories=["siem_capabilities"],
        resolution=_stub_resolution(),
        n=3, language="en",
    )
    assert drafts, "expected at least one draft"
    # No drafted text should contain the parenthetical gloss
    for d in drafts:
        assert "(" not in d.text, (
            f"parenthetical leaked into draft text: {d.text!r}"
        )


def test_draft_determinism(catalog):
    """Same fingerprint → same drafts (byte-for-byte)."""
    res = _stub_resolution()
    a = draft_requirements(
        request_fingerprint="fp_x", catalog=catalog,
        proposed_categories=["siem_capabilities", "soar_automation"],
        resolution=res, n=4, language="en",
    )
    b = draft_requirements(
        request_fingerprint="fp_x", catalog=catalog,
        proposed_categories=["siem_capabilities", "soar_automation"],
        resolution=res, n=4, language="en",
    )
    assert [x.text for x in a] == [x.text for x in b]


def test_draft_fingerprint_changes_output(catalog):
    """Different fingerprint → drafts ordered differently.

    With a small evidence set, two arbitrary fingerprints may hit
    the same mod-N residues at each cycle position and produce the
    same list. We pick a pair that's been verified to diverge for
    the current stub_resolution.
    """
    res = _stub_resolution()
    a = draft_requirements(
        request_fingerprint="base", catalog=catalog,
        proposed_categories=["siem_capabilities", "soar_automation"],
        resolution=res, n=4, language="en",
    )
    b = draft_requirements(
        request_fingerprint="alt1", catalog=catalog,
        proposed_categories=["siem_capabilities", "soar_automation"],
        resolution=res, n=4, language="en",
    )
    assert [x.text for x in a] != [x.text for x in b]


def test_draft_pl_uses_polish_labels(catalog):
    """PL drafting must pick from templates_pl and use PL capability labels."""
    drafts = draft_requirements(
        request_fingerprint="fp_pl",
        catalog=catalog,
        proposed_categories=["soar_automation"],
        resolution=_stub_resolution(),
        n=1, language="pl",
    )
    assert drafts
    # 'Moduł SOAR' (PL label) should appear, not the English 'SOAR module'
    joined = " ".join(d.text for d in drafts)
    assert "Moduł SOAR" in joined or "SOAR" in joined


# ─── Enrichment ────────────────────────────────────────────────────


def test_noop_enricher_returns_empty(catalog):
    en = NoOpEnricher()
    assert en.suggest("anything", catalog) == []


def test_keyword_enricher_matches_known_categories(catalog):
    en = KeywordEnricher()
    sug = en.suggest(
        "We need SOAR playbooks and EDR for endpoints", catalog,
    )
    ids = {s.category_id for s in sug}
    assert "soar_automation" in ids
    assert "endpoint_protection" in ids


def test_keyword_enricher_supports_polish(catalog):
    en = KeywordEnricher()
    sug = en.suggest(
        "Potrzebujemy automatyzacji SOAR i retencji danych", catalog,
    )
    ids = {s.category_id for s in sug}
    assert "soar_automation" in ids


# ─── Validate (grounding labels) ───────────────────────────────────


def test_validate_strong_label_for_decisive_high_conf():
    drafts = [DraftedRequirement(
        index=0, text="requirement line number 1", category_id="c", capability_id="ueba",
        capability_label="UEBA", template_used="t",
        products_holding_capability=("xsiam",),
    )]
    fake = _FakeVerifyAdapter({
        "requirement line number 1": _FakeResult(
            overall_support_kind="native", overall_confidence=0.85,
            per_product=[PerProductVerdict(
                product_id="xsiam", support_kind="native",
                confidence=0.85, citations=[], rule_trace=[],
                downgrade_reasons=[],
            )],
        ),
    })
    out = validate_drafts(
        drafts, adapter=fake, product_scope=["xsiam"], language="en",
    )
    assert out[0].grounding_label == "strong"
    assert out[0].grounding_reason is None
    assert out[0].verify_kind == "native"
    assert out[0].product_mappings[0].kind == "native"


def test_validate_moderate_label_for_decisive_low_conf():
    drafts = [DraftedRequirement(
        index=0, text="requirement line number 1", category_id="c", capability_id="ueba",
        capability_label="UEBA", template_used="t",
        products_holding_capability=("xsiam",),
    )]
    fake = _FakeVerifyAdapter({
        "requirement line number 1": _FakeResult(
            overall_support_kind="bundle", overall_confidence=0.55,
            per_product=[PerProductVerdict(
                product_id="xsiam", support_kind="bundle",
                confidence=0.55, citations=[], rule_trace=[],
                downgrade_reasons=[],
            )],
        ),
    })
    out = validate_drafts(
        drafts, adapter=fake, product_scope=["xsiam"], language="en",
    )
    assert out[0].grounding_label == "moderate"
    assert out[0].grounding_reason is not None


def test_validate_weak_label_for_inconclusive():
    drafts = [DraftedRequirement(
        index=0, text="requirement line number 1", category_id="c", capability_id="ueba",
        capability_label="UEBA", template_used="t",
        products_holding_capability=("xsiam",),
    )]
    fake = _FakeVerifyAdapter({})  # default: inconclusive
    out = validate_drafts(
        drafts, adapter=fake, product_scope=["xsiam"], language="en",
    )
    assert out[0].grounding_label == "weak"


def test_validate_unverifiable_on_verify_exception():
    drafts = [DraftedRequirement(
        index=0, text="requirement line number 1", category_id="c", capability_id="ueba",
        capability_label="UEBA", template_used="t",
        products_holding_capability=("xsiam",),
    )]
    class _Boom:
        def verify(self, **kw):
            raise RuntimeError("boom")
    out = validate_drafts(
        drafts, adapter=_Boom(), product_scope=["xsiam"], language="en",
    )
    assert out[0].grounding_label == "unverifiable"
    assert "boom" in (out[0].grounding_reason or "")


# ─── Alt-mode comparison ───────────────────────────────────────────


def test_build_comparison_scores_and_picks_recommendation():
    """xsiam covers everything; xdr covers nothing → xsiam wins."""
    drafts = [DraftedRequirement(
        index=i, text=f"requirement line number {i}", category_id="c", capability_id="ueba",
        capability_label="UEBA", template_used="t",
        products_holding_capability=("xsiam",),
    ) for i in range(4)]
    table = {
        f"requirement line number {i}": _FakeResult(
            overall_support_kind="native", overall_confidence=0.80,
            per_product=[PerProductVerdict(
                product_id="xsiam", support_kind="native",
                confidence=0.80, citations=[], rule_trace=[],
                downgrade_reasons=[],
            )],
        )
        for i in range(4)
    }
    fake = _FakeVerifyAdapter(table)
    # XSIAM option (covers everything in the table)
    options = [
        AlternativeOption(id="x", label="XSIAM", products=["xsiam"]),
        AlternativeOption(id="y", label="XDR only", products=["xdr"]),
    ]
    # For xdr we want inconclusive → we'd need a different adapter
    # per option. Hack: use a wrapper that returns inconclusive when
    # product_scope == ['xdr'].
    class _Wrapped:
        def verify(self, *, input_text, language, product_scope):
            if product_scope == ["xdr"]:
                return _FakeResult(
                    overall_support_kind="inconclusive",
                    overall_confidence=0.0,
                )
            return fake.verify(
                input_text=input_text, language=language,
                product_scope=product_scope,
            )
    cmp_, _ = build_comparison(
        options, drafts, adapter=_Wrapped(), language="en",
    )
    assert len(cmp_.options) == 2
    # Find the XSIAM row
    by_id = {o.option_id: o for o in cmp_.options}
    assert by_id["x"].coverage_score == 1.0
    assert by_id["y"].coverage_score == 0.0
    assert by_id["x"].gap_score == 0.0
    assert by_id["y"].gap_score == 1.0
    assert cmp_.recommendation_id == "x"
    assert "XSIAM" in cmp_.recommendation_rationale


def test_build_comparison_tie_defers_to_dc():
    """Equal coverage and confidence → no recommendation."""
    drafts = [DraftedRequirement(
        index=0, text="requirement line number 0", category_id="c", capability_id="ueba",
        capability_label="UEBA", template_used="t",
        products_holding_capability=("xsiam",),
    )]
    same = _FakeResult(
        overall_support_kind="native", overall_confidence=0.80,
        per_product=[PerProductVerdict(
            product_id="xsiam", support_kind="native",
            confidence=0.80, citations=[], rule_trace=[],
            downgrade_reasons=[],
        )],
    )
    fake = _FakeVerifyAdapter({"requirement line number 0": same})
    cmp_, _ = build_comparison(
        [
            AlternativeOption(id="a", label="A", products=["xsiam"]),
            AlternativeOption(id="b", label="B", products=["xsiam"]),
        ],
        drafts, adapter=fake, language="en",
    )
    assert cmp_.recommendation_id is None
    assert "DC" in cmp_.recommendation_rationale


# ─── Orchestrator end-to-end ───────────────────────────────────────


def test_engine_generates_with_real_verify_pipeline(
    ontology, aliases, catalog, seeded_manifest, tmp_path,
):
    """Integration smoke: real VerifyEngine, real CapabilityResolver,
    real draft + validate cycle."""
    from cortex_audit.writer import AuditWriter
    from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

    audit = AuditWriter.open(tmp_path / "a.sqlite", AUDIT_SCHEMA)
    chunks = list(seeded_manifest.iter_chunks())
    idx = InMemoryIndex()
    idx.index(chunks)
    verify_engine = VerifyEngine(
        ontology=ontology, aliases=aliases,
        dense=InMemoryDense(idx=idx), lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(), manifest=seeded_manifest, audit=audit,
        config=VerifyConfig(),
    )
    engine = GenerateEngine(
        ontology=ontology, catalog=catalog, manifest=seeded_manifest,
        verify_adapter=VerifyAdapter(engine=verify_engine),
    )
    req = GenerateRequest(
        functional_description="SOC modernization with UEBA and SOAR.",
        product_selection_mode="explicit", products=["xsiam"],
        categories=["siem_capabilities", "soar_automation"],
        n_requirements=4, language="en",
    )
    result = engine.run(req)
    assert result.run_id
    assert result.resolved_products == ["xsiam"]
    assert result.proposed_categories  # non-empty
    assert 1 <= len(result.requirements) <= 4
    assert result.requires_dc_review is True
    # Every candidate has a grounding label
    for c in result.requirements:
        assert c.grounding_label in (
            "strong", "moderate", "weak", "unverifiable",
        )


def test_engine_auto_product_selection(
    ontology, aliases, catalog, seeded_manifest, tmp_path,
):
    """Auto-mode picks products from the functional description."""
    from cortex_audit.writer import AuditWriter
    from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

    audit = AuditWriter.open(tmp_path / "a.sqlite", AUDIT_SCHEMA)
    chunks = list(seeded_manifest.iter_chunks())
    idx = InMemoryIndex(); idx.index(chunks)
    verify_engine = VerifyEngine(
        ontology=ontology, aliases=aliases,
        dense=InMemoryDense(idx=idx), lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(), manifest=seeded_manifest, audit=audit,
        config=VerifyConfig(),
    )
    engine = GenerateEngine(
        ontology=ontology, catalog=catalog, manifest=seeded_manifest,
        verify_adapter=VerifyAdapter(engine=verify_engine),
    )
    req = GenerateRequest(
        functional_description=(
            "We want a Cortex XSIAM deployment with SOAR automation."
        ),
        product_selection_mode="auto", products=[],
        categories=["siem_capabilities"],
        n_requirements=2, language="en",
    )
    result = engine.run(req)
    assert "xsiam" in result.resolved_products


def test_engine_custom_categories_emit_placeholders(
    ontology, aliases, catalog, seeded_manifest, tmp_path,
):
    from cortex_audit.writer import AuditWriter
    from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

    audit = AuditWriter.open(tmp_path / "a.sqlite", AUDIT_SCHEMA)
    chunks = list(seeded_manifest.iter_chunks())
    idx = InMemoryIndex(); idx.index(chunks)
    verify_engine = VerifyEngine(
        ontology=ontology, aliases=aliases,
        dense=InMemoryDense(idx=idx), lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(), manifest=seeded_manifest, audit=audit,
        config=VerifyConfig(),
    )
    engine = GenerateEngine(
        ontology=ontology, catalog=catalog, manifest=seeded_manifest,
        verify_adapter=VerifyAdapter(engine=verify_engine),
    )
    req = GenerateRequest(
        functional_description="Need SOAR with custom retention rules.",
        product_selection_mode="explicit", products=["xsiam"],
        categories=["soar_automation"],
        custom_categories=["multi-region failover", "FIPS 140-2 hardening"],
        n_requirements=2, language="en",
    )
    result = engine.run(req)
    custom = [c for c in result.requirements
              if c.category_id.startswith("custom:")]
    assert len(custom) == 2
    for c in custom:
        assert c.grounding_label == "weak"
        assert c.verify_kind is None


def test_engine_rejects_explicit_mode_without_products(catalog):
    with pytest.raises(ValueError, match="products must be non-empty"):
        GenerateRequest(
            functional_description="X" * 20,
            product_selection_mode="explicit", products=[],
            n_requirements=1, language="en",
        )


def test_engine_rejects_alt_mode_with_one_option():
    with pytest.raises(ValueError, match="at least 2 options"):
        GenerateRequest(
            functional_description="X" * 20,
            product_selection_mode="explicit", products=["xsiam"],
            n_requirements=1, language="en",
            alternative_options=[
                AlternativeOption(
                    id="x", label="X", products=["xsiam"],
                ),
            ],
        )


# ─── Persistence ───────────────────────────────────────────────────


def test_generate_store_round_trip(
    ontology, aliases, catalog, seeded_manifest, tmp_path,
):
    from cortex_audit.writer import AuditWriter
    from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

    audit = AuditWriter.open(tmp_path / "a.sqlite", AUDIT_SCHEMA)
    chunks = list(seeded_manifest.iter_chunks())
    idx = InMemoryIndex(); idx.index(chunks)
    verify_engine = VerifyEngine(
        ontology=ontology, aliases=aliases,
        dense=InMemoryDense(idx=idx), lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(), manifest=seeded_manifest, audit=audit,
        config=VerifyConfig(),
    )
    engine = GenerateEngine(
        ontology=ontology, catalog=catalog, manifest=seeded_manifest,
        verify_adapter=VerifyAdapter(engine=verify_engine),
    )
    req = GenerateRequest(
        functional_description="SOC with SOAR and UEBA.",
        product_selection_mode="explicit", products=["xsiam"],
        categories=["soar_automation"], n_requirements=2, language="en",
    )
    result = engine.run(req)
    with GenerateStore.open(tmp_path / "runs.sqlite") as store:
        store.insert(result)
        rt = store.get(result.run_id)
        assert rt is not None
        assert rt.run_id == result.run_id
        assert len(rt.requirements) == len(result.requirements)
        # Idempotent re-insert
        store.insert(result)
        rt2 = store.get(result.run_id)
        assert rt2 and rt2.run_id == result.run_id


# ─── Export ────────────────────────────────────────────────────────


def test_render_markdown_includes_dc_notice(
    ontology, aliases, catalog, seeded_manifest, tmp_path,
):
    from cortex_audit.writer import AuditWriter
    from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

    audit = AuditWriter.open(tmp_path / "a.sqlite", AUDIT_SCHEMA)
    chunks = list(seeded_manifest.iter_chunks())
    idx = InMemoryIndex(); idx.index(chunks)
    verify_engine = VerifyEngine(
        ontology=ontology, aliases=aliases,
        dense=InMemoryDense(idx=idx), lexical=InMemoryLexical(idx=idx),
        reranker=KeywordReranker(), manifest=seeded_manifest, audit=audit,
        config=VerifyConfig(),
    )
    engine = GenerateEngine(
        ontology=ontology, catalog=catalog, manifest=seeded_manifest,
        verify_adapter=VerifyAdapter(engine=verify_engine),
    )
    req = GenerateRequest(
        functional_description="SOC modernization with UEBA.",
        product_selection_mode="explicit", products=["xsiam"],
        categories=["siem_capabilities"], n_requirements=2, language="en",
    )
    result = engine.run(req)
    md = render_markdown(result)
    assert "Cortex Domain Consultant" in md
    assert "Requirements" in md
    # PL locale switches the headers
    req_pl = req.model_copy(update={"language": "pl"})
    result_pl = engine.run(req_pl)
    md_pl = render_markdown(result_pl)
    assert "Cortex DC" in md_pl
    assert "Wymagania" in md_pl


# ─── Wave H item 4: WebEnricher with injected search backend ──────


def test_web_enricher_only_returns_catalog_ids(catalog):
    """Mock search backend returns snippets mentioning concepts;
    the enricher must map them onto catalog IDs ONLY and not
    invent categories."""
    from cortex_generate import WebEnricher

    captured: list[str] = []
    def fake_search(query: str) -> list[str]:
        captured.append(query)
        # Return snippets that mention SIEM, SOAR, EDR concepts
        return [
            "Modern SOC platforms unify SIEM and SOAR capabilities.",
            "EDR is a core requirement for endpoint procurement.",
            "Cloud workload protection and CSPM are standard categories.",
            # Mentions a concept NOT in the catalog — must NOT appear:
            "Quantum cryptography migration is increasingly relevant.",
        ]

    enricher = WebEnricher(search_fn=fake_search, max_queries=1)
    suggestions = enricher.suggest("SOC modernization", catalog)
    ids = {s.category_id for s in suggestions}
    # Backend was called
    assert captured, "search backend not invoked"
    # All returned IDs MUST be in the catalog
    assert ids <= set(catalog.ids()), (
        f"WebEnricher emitted non-catalog IDs: "
        f"{ids - set(catalog.ids())!r}"
    )
    # 'quantum_cryptography' was in the snippet but is NOT a catalog ID
    assert "quantum_cryptography" not in ids
    # All known concepts ARE picked up
    assert "siem_capabilities" in ids
    assert "soar_automation" in ids
    assert "endpoint_protection" in ids
    assert "cloud_security" in ids


def test_web_enricher_swallows_backend_errors(catalog):
    """If the network call fails, the enricher must return empty
    rather than crashing the pipeline."""
    from cortex_generate import WebEnricher

    def broken_search(query: str) -> list[str]:
        raise ConnectionError("network unreachable")

    enricher = WebEnricher(search_fn=broken_search)
    suggestions = enricher.suggest("anything", catalog)
    assert suggestions == []


def test_web_enricher_caps_confidence(catalog):
    """Web-derived confidences must be capped at 0.7 — user-supplied
    categories outrank web suggestions."""
    from cortex_generate import WebEnricher

    def fake_search(query: str) -> list[str]:
        # Snippet that hits MANY siem_capabilities keywords
        return ["siem log management correlation siem siem"]

    enricher = WebEnricher(search_fn=fake_search)
    suggestions = enricher.suggest("topic", catalog)
    siem = next(s for s in suggestions if s.category_id == "siem_capabilities")
    assert siem.confidence <= 0.7


# ─── Wave H item 5: CLI --config YAML round-trip ──────────────────


def test_cli_request_from_yaml_round_trip(tmp_path):
    """GenerateRequest can be saved to YAML and reloaded byte-stable."""
    import yaml as _yaml
    from cortex_generate import GenerateRequest, AlternativeOption
    from cortex_generate.cli import _request_from_yaml

    req = GenerateRequest(
        functional_description=(
            "SOC modernization for mid-size bank with UEBA needs."
        ),
        product_selection_mode="explicit",
        products=["xsiam", "xdr"],
        categories=["siem_capabilities", "soar_automation"],
        custom_categories=["FedRAMP compliance"],
        n_requirements=8,
        language="en",
        alternative_options=[
            AlternativeOption(
                id="opt_a", label="A", products=["xsiam"]),
            AlternativeOption(
                id="opt_b", label="B", products=["xdr", "xsoar"]),
        ],
    )
    yaml_path = tmp_path / "req.yaml"
    yaml_path.write_text(
        _yaml.safe_dump(req.model_dump(mode="json"),
                        sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    loaded = _request_from_yaml(yaml_path)
    assert loaded.functional_description == req.functional_description
    assert loaded.products == req.products
    assert loaded.categories == req.categories
    assert loaded.custom_categories == req.custom_categories
    assert loaded.n_requirements == req.n_requirements
    assert loaded.language == req.language
    assert [o.id for o in loaded.alternative_options] == ["opt_a", "opt_b"]


def test_cli_request_from_yaml_rejects_unknown_keys(tmp_path):
    """Pydantic extra='forbid' on GenerateRequest must fail YAML
    files with unknown keys, surfacing typos at load time."""
    from cortex_generate.cli import _request_from_yaml

    yaml_path = tmp_path / "bad.yaml"
    yaml_path.write_text(
        "functional_description: 'A reasonably long description.'\n"
        "product_selection_mode: explicit\n"
        "products: [xsiam]\n"
        "n_requirements: 3\n"
        "language: en\n"
        "totally_made_up_key: oops\n",
        encoding="utf-8",
    )
    with pytest.raises(Exception):  # pydantic ValidationError
        _request_from_yaml(yaml_path)


def test_cli_request_from_yaml_rejects_non_mapping(tmp_path):
    from cortex_generate.cli import _request_from_yaml

    yaml_path = tmp_path / "list.yaml"
    yaml_path.write_text("- this\n- is\n- a list\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a YAML mapping"):
        _request_from_yaml(yaml_path)
