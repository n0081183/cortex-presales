"""End-to-end GENERATE flow.

GenerateEngine.run(request) executes the seven-stage contract:
  1. resolve products (explicit or auto)
  2. derive evidenced capabilities from local manifest
  3. enrich category coverage (optional, pluggable)
  4. propose final category list
  5. draft candidate requirements
  6. validate each candidate via VERIFY
  7. (alt mode) score options + pick recommendation
  8. assemble GenerateResult

Every stage produces immutable IR and is logged via the audit
writer when one is configured (mirrors the VERIFY engine pattern).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional
from uuid import uuid4

from cortex_corpus.manifest import ManifestStore
from cortex_ir.categories import CategoryCatalog
from cortex_ir.ontology import ProductOntology
from cortex_ir.types import Locale, ProductId, RunId, utcnow

from cortex_generate.capabilities import (
    CapabilityResolution, CapabilityResolver, EvidencedCapability,
)
from cortex_generate.compare import build_comparison
from cortex_generate.draft import DraftedRequirement, draft_requirements
from cortex_generate.enrichment import (
    CategoryEnricher, EnrichmentSuggestion, NoOpEnricher,
)
from cortex_generate.ir import (
    AlternativeOption, GenerateCandidate, GenerateRequest, GenerateResult,
)
from cortex_generate.validate import VerifyAdapter, validate_drafts


def _placeholder_candidate_id(label: str) -> str:
    """Deterministic ID for a custom-category placeholder."""
    h = hashlib.sha256(f"custom:{label}".encode("utf-8")).hexdigest()
    return f"gen_{h[:16]}"


@dataclass
class GenerateEngine:
    """Stateless orchestrator. Inject one once per process and call
    `run()` per request."""
    ontology: ProductOntology
    catalog: CategoryCatalog
    manifest: ManifestStore
    verify_adapter: VerifyAdapter
    enricher: CategoryEnricher = field(default_factory=NoOpEnricher)

    def run(self, request: GenerateRequest) -> GenerateResult:
        run_id: RunId = uuid4().hex  # type: ignore[assignment]
        created_at = utcnow()

        # 1. Resolve products
        resolved_products = self._resolve_products(request)

        # 2. Derive evidenced capabilities
        resolver = CapabilityResolver(self.ontology, self.manifest)
        resolution = resolver.resolve(resolved_products)

        # 3 + 4. Propose categories
        proposed_categories = self._propose_categories(request, resolution)

        # 5. Draft
        fingerprint = self._request_fingerprint(
            request, resolved_products, proposed_categories,
        )
        drafts = draft_requirements(
            request_fingerprint=fingerprint,
            catalog=self.catalog,
            proposed_categories=proposed_categories,
            resolution=resolution,
            n=request.n_requirements,
            language=request.language,
        )

        # 6. Validate (always run primary requirements list against
        #    the resolved product set, even in alt mode — gives the
        #    main report)
        candidates = validate_drafts(
            drafts,
            adapter=self.verify_adapter,
            product_scope=resolved_products,
            language=request.language,
        )

        # 6b. Surface user-supplied free-text categories that didn't
        # map to an evidenced catalog category. The contract says
        # these are emitted but explicitly marked weak.
        candidates.extend(
            self._custom_category_placeholders(request, proposed_categories)
        )

        # 7. Alt mode comparison
        comparison = None
        if request.alternative_options:
            comparison, _per_opt = build_comparison(
                list(request.alternative_options),
                drafts,
                adapter=self.verify_adapter,
                language=request.language,
            )

        # 8. Assemble
        completed_at = utcnow()
        return GenerateResult(
            run_id=run_id,
            request=request,
            proposed_categories=proposed_categories,
            resolved_products=resolved_products,
            requirements=candidates,
            comparison=comparison,
            requires_dc_review=True,
            created_at=created_at,
            completed_at=completed_at,
        )

    # ─── internal stages ──────────────────────────────────────────

    def _resolve_products(self, request: GenerateRequest) -> list[ProductId]:
        if request.product_selection_mode == "explicit":
            return list(request.products)
        # Auto: keyword-match the functional description against
        # product labels / aliases. Fall back to the full ontology.
        desc = request.functional_description.lower()
        hits: list[str] = []
        for p in self.ontology.products:
            tokens = [p.id, p.label_en, p.label_pl, *p.aliases]
            for t in tokens:
                if t and t.lower() in desc:
                    hits.append(p.id)
                    break
        if hits:
            # Dedupe preserving order
            seen: set[str] = set()
            result = []
            for h in hits:
                if h not in seen:
                    seen.add(h)
                    result.append(h)
            return result
        # No hits — fall back to all products
        return self.ontology.product_ids()

    def _custom_category_placeholders(
        self, request: GenerateRequest, proposed: list[str],
    ) -> list[GenerateCandidate]:
        """Emit one placeholder candidate per free-text custom category.

        These bypass VERIFY: we don't have an ontology capability to
        ground against, so we surface the user's intent verbatim and
        flag it 'weak' so the DC sees and addresses it.
        """
        if not request.custom_categories:
            return []
        known = set(proposed)
        out: list[GenerateCandidate] = []
        is_pl = request.language == "pl"
        for raw in request.custom_categories:
            label = raw.strip()
            if not label or label in known:
                continue
            if is_pl:
                text = (
                    f"Rozwiązanie musi wspierać następujący obszar: "
                    f"{label}."
                )
                rationale = (
                    f"Element zaproponowany przez użytkownika "
                    f"(\u201E{label}\u201D). Brak dopasowania w katalogu "
                    f"kategorii \u2014 wymaga weryfikacji Cortex DC."
                )
            else:
                text = (
                    f"The solution shall support the following area: "
                    f"{label}."
                )
                rationale = (
                    f"User-supplied free-text category ('{label}'). "
                    f"No matching ontology capability \u2014 DC must "
                    f"verify and refine."
                )
            out.append(GenerateCandidate(
                candidate_id=_placeholder_candidate_id(label),
                category_id=f"custom:{label[:30]}",
                capability_id="custom_unmapped",
                text=text, rationale=rationale,
                language=request.language,
                grounding_label="weak",
                grounding_reason=(
                    "user-supplied custom category, no catalog match"
                ),
                verify_run_id=None, verify_kind=None,
                verify_confidence=None,
                product_mappings=[], citations=[],
            ))
        return out

    def _propose_categories(
        self,
        request: GenerateRequest,
        resolution: CapabilityResolution,
    ) -> list[str]:
        """Choose which categories to draft from.

        Priority order:
          1. User-supplied category IDs (if any), filtered to known
          2. Enricher suggestions (if any, deduped vs user picks)
          3. If still empty, all catalog categories with ≥1 evidenced
             capability

        Categories that have NO evidenced capabilities in the current
        resolution are dropped — drafting from them would produce
        ungroundable requirements.
        """
        known = set(self.catalog.ids())
        ev_caps = {c.capability_id for c in resolution.evidenced}

        def has_evidence(cat_id: str) -> bool:
            try:
                cat = self.catalog.get(cat_id)
            except KeyError:
                return False
            return any(c in ev_caps for c in cat.capabilities)

        proposed: list[str] = []
        seen: set[str] = set()

        # 1. user-supplied
        for cid in request.categories:
            if cid in known and cid not in seen and has_evidence(cid):
                proposed.append(cid)
                seen.add(cid)

        # 2. enricher
        if request.enable_internet_enrichment:
            suggestions: list[EnrichmentSuggestion] = self.enricher.suggest(
                request.functional_description, self.catalog,
            )
            # Sort by confidence descending
            for s in sorted(suggestions, key=lambda s: -s.confidence):
                if s.category_id in known and s.category_id not in seen \
                        and has_evidence(s.category_id):
                    proposed.append(s.category_id)
                    seen.add(s.category_id)

        # 3. fallback if still empty
        if not proposed:
            for cat in self.catalog.categories:
                if cat.id not in seen and has_evidence(cat.id):
                    proposed.append(cat.id)
                    seen.add(cat.id)

        return proposed

    def _request_fingerprint(
        self,
        request: GenerateRequest,
        resolved_products: list[str],
        proposed_categories: list[str],
    ) -> str:
        """A stable string that two identical requests share. Drives
        deterministic draft selection."""
        parts = [
            request.functional_description,
            ",".join(resolved_products),
            ",".join(proposed_categories),
            ",".join(request.custom_categories),
            str(request.n_requirements),
            request.language,
            request.style_instructions or "",
        ]
        return hashlib.sha256(
            "\x1f".join(parts).encode("utf-8"),
        ).hexdigest()
