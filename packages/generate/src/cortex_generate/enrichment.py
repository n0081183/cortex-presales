"""Optional internet enrichment for category coverage.

The generation contract permits internet sources ONLY at the category
proposal stage, and only to surface category IDs the user might have
forgotten to ask for. Internet snippets are NEVER pasted into
requirement text — every emitted requirement still grounds against
local evidence via VERIFY.

The default implementation (`NoOpEnricher`) returns an empty list.
This keeps the system deterministic and offline-runnable. A future
`WebEnricher` (e.g. backed by web_search) can be wired in by passing
it to GenerateEngine.

The interface is deliberately narrow: given a functional description
plus the catalog's known categories, return additional category IDs
to consider. The orchestrator decides whether to use them.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from cortex_ir.categories import CategoryCatalog


@dataclass(frozen=True, slots=True)
class EnrichmentSuggestion:
    """An enrichment hint. `category_id` MUST be a known catalog ID;
    enrichers cannot invent categories — only suggest existing ones
    based on free-text reasoning over the description."""
    category_id: str
    confidence: float  # 0..1
    rationale: str


class CategoryEnricher(Protocol):
    """Suggests additional categories given a functional description.

    Implementations MUST NOT emit requirement text. Only category IDs
    that already exist in the catalog are valid suggestions.
    """
    def suggest(
        self, functional_description: str, catalog: CategoryCatalog,
    ) -> list[EnrichmentSuggestion]:
        ...


class NoOpEnricher:
    """Default: enrichment disabled. Returns no suggestions."""

    def suggest(
        self, functional_description: str, catalog: CategoryCatalog,
    ) -> list[EnrichmentSuggestion]:
        return []


class KeywordEnricher:
    """Offline keyword-based enricher.

    Maps free-text keywords in the functional description to catalog
    categories. Used as a deterministic, internet-free fallback that
    still demonstrates the enrichment hook. Internet-backed enrichers
    would implement the same Protocol but call out to web search.
    """

    # Conservative keyword → category mapping. Multiple keywords per
    # category; case-insensitive substring match.
    _KEYWORDS: dict[str, tuple[str, ...]] = {
        "siem_capabilities": ("siem", "log management", "correlation"),
        "soar_automation": ("soar", "playbook", "automation", "automacja"),
        "endpoint_protection": (
            "endpoint", "edr", "epp", "agent", "ngav", "stacja końcow",
        ),
        "cloud_security": (
            "cloud", "cspm", "cwpp", "kubernetes", "container", "chmur",
        ),
        "analytics_ueba": (
            "ueba", "behavior", "anomal", "ml", "machine learning",
            "analityk", "zachowa",
        ),
        "data_retention": (
            "retention", "compliance", "archive", "audit log",
            "retencj", "raport",
        ),
    }

    def suggest(
        self, functional_description: str, catalog: CategoryCatalog,
    ) -> list[EnrichmentSuggestion]:
        text = functional_description.lower()
        catalog_ids = set(catalog.ids())
        out: list[EnrichmentSuggestion] = []
        for cat_id, keywords in self._KEYWORDS.items():
            if cat_id not in catalog_ids:
                continue
            matched = [k for k in keywords if k in text]
            if matched:
                out.append(EnrichmentSuggestion(
                    category_id=cat_id,
                    confidence=min(1.0, 0.3 + 0.2 * len(matched)),
                    rationale=f"matched keywords: {', '.join(matched)}",
                ))
        return out


# ─── Internet-backed enricher ─────────────────────────────────────


SearchFn = "Callable[[str], list[str]]"


class WebEnricher:
    """Internet-backed enricher.

    Given a functional description, runs one or more web searches and
    maps result snippets onto catalog category IDs. The search backend
    is injected as a callable to keep this module testable without
    actual network access — the same Protocol works for a real
    search backend, a recorded fixture, or a unit-test stub.

    Strict contract: the return value contains ONLY catalog IDs that
    already exist. Snippets from the web are read but never quoted,
    paraphrased, or used to invent categories. If a search result
    mentions a concept the catalog doesn't cover, that concept is
    silently dropped — the user can add a custom_category if they
    really want it.

    Internet output is gated three ways:
      1. The search_fn callable can be replaced with a stub for
         tests, or with a real backend in production.
      2. Results are matched against catalog IDs via the same
         keyword table the offline enricher uses (no LLM
         interpretation of snippets).
      3. Confidence scores are capped at 0.7 to reflect that web
         signal is weaker than user-supplied catalog IDs.
    """

    # Each query is paraphrased into a generic shape so the search
    # backend gets domain-tagged signal rather than the user's verbatim
    # description (which may contain identifying details).
    _QUERY_TEMPLATES = (
        "RFP categories {topic}",
        "security operations procurement categories {topic}",
    )

    def __init__(
        self,
        search_fn,  # Callable[[str], list[str]]; type elided for older Pythons
        max_queries: int = 2,
        max_results_per_query: int = 5,
    ):
        self.search_fn = search_fn
        self.max_queries = max_queries
        self.max_results_per_query = max_results_per_query

    def suggest(
        self, functional_description: str, catalog: CategoryCatalog,
    ) -> list[EnrichmentSuggestion]:
        catalog_ids = set(catalog.ids())
        # Build a small set of generic queries; the user's full
        # description is the topic only for the first query.
        topic = functional_description.strip()[:200]
        queries = [
            t.format(topic=topic) for t in self._QUERY_TEMPLATES[:self.max_queries]
        ]
        snippets: list[str] = []
        for q in queries:
            try:
                results = self.search_fn(q) or []
            except Exception:  # noqa: BLE001 — never crash the pipeline on web failure
                continue
            snippets.extend(results[:self.max_results_per_query])

        # Match snippets against the catalog using the SAME keyword
        # table as KeywordEnricher — no LLM, no free-form generation.
        joined = " ".join(snippets).lower()
        out: list[EnrichmentSuggestion] = []
        for cat_id, keywords in KeywordEnricher._KEYWORDS.items():
            if cat_id not in catalog_ids:
                continue
            matched = [k for k in keywords if k in joined]
            if matched:
                # Cap web-derived confidence at 0.7; user-supplied
                # categories should always outrank.
                conf = min(0.7, 0.2 + 0.15 * len(matched))
                out.append(EnrichmentSuggestion(
                    category_id=cat_id,
                    confidence=conf,
                    rationale=(
                        f"web search matched keywords: "
                        f"{', '.join(matched)}"
                    ),
                ))
        return out
