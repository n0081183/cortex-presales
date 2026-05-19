"""Generate mode — evidence-first RFP requirement generation.

Public API:
    GenerateRequest, GenerateResult, GenerateCandidate
    AlternativeOption, ProductComparison, OptionScore
    GenerateEngine
    GenerateStore
    VerifyAdapter
    NoOpEnricher, KeywordEnricher
    render_markdown
"""
from cortex_generate.enrichment import (
    CategoryEnricher, EnrichmentSuggestion, KeywordEnricher, NoOpEnricher,
    WebEnricher,
)
from cortex_generate.export import render_markdown
from cortex_generate.ir import (
    AlternativeOption, GenerateCandidate, GenerateRequest, GenerateResult,
    OptionScore, ProductComparison, ProductMapping,
)
from cortex_generate.orchestrator import GenerateEngine
from cortex_generate.persistence import GenerateStore
from cortex_generate.validate import VerifyAdapter, validate_drafts

__all__ = [
    "AlternativeOption",
    "CategoryEnricher",
    "EnrichmentSuggestion",
    "GenerateCandidate",
    "GenerateEngine",
    "GenerateRequest",
    "GenerateResult",
    "GenerateStore",
    "KeywordEnricher",
    "NoOpEnricher",
    "OptionScore",
    "ProductComparison",
    "ProductMapping",
    "VerifyAdapter",
    "WebEnricher",
    "render_markdown",
    "validate_drafts",
]
