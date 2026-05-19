"""Resolve which capabilities have local documentation evidence.

The ontology declares which capabilities each product includes. The
manifest holds the actual indexed chunks. A capability is *evidenced*
when at least one chunk for the product mentions the capability label
or its alias.

This is the foundation of the evidence-first contract: GENERATE only
draws from evidenced capabilities. Capabilities listed in the
ontology but missing from indexed documentation are flagged and
either skipped or surfaced as low-grounding candidates.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from cortex_corpus.manifest import ManifestStore
from cortex_ir.ontology import (
    CapabilityDefinition, ProductDefinition, ProductOntology,
)


@dataclass(frozen=True, slots=True)
class EvidencedCapability:
    """A capability backed by ≥1 indexed chunk for at least one
    product in the requested set."""
    capability_id: str
    capability_label_en: str
    capability_label_pl: str
    products: tuple[str, ...]       # products that include this capability
    chunk_count_by_product: dict[str, int]

    @property
    def total_chunk_count(self) -> int:
        return sum(self.chunk_count_by_product.values())


@dataclass(frozen=True, slots=True)
class CapabilityResolution:
    """Result of resolving capabilities for a product set."""
    evidenced: list[EvidencedCapability]
    unevidenced: list[CapabilityDefinition]  # in ontology but no chunks


class CapabilityResolver:
    """Joins the ontology against the manifest to produce per-product
    capability evidence counts.

    The match is intentionally simple — case-insensitive substring of
    the capability's EN or PL label within the chunk text. This
    mirrors how the VERIFY pipeline matches capabilities for grounding
    and keeps GENERATE consistent with downstream validation.
    """

    def __init__(self, ontology: ProductOntology, manifest: ManifestStore):
        self.ontology = ontology
        self.manifest = manifest
        self._cap_by_id: dict[str, CapabilityDefinition] = {
            c.id: c for c in ontology.capabilities
        }

    def resolve(self, products: Iterable[str]) -> CapabilityResolution:
        product_ids = list(products)
        # Capabilities advertised by ANY of the requested products
        candidate_cap_ids: set[str] = set()
        product_defs: list[ProductDefinition] = []
        for pid in product_ids:
            try:
                pd = self.ontology.product(pid)
            except KeyError:
                continue
            product_defs.append(pd)
            for cid in pd.includes_capabilities:
                candidate_cap_ids.add(cid)

        evidenced: list[EvidencedCapability] = []
        unevidenced: list[CapabilityDefinition] = []

        for cap_id in sorted(candidate_cap_ids):
            cap = self._cap_by_id.get(cap_id)
            if cap is None:
                continue
            # For each product that includes this capability, count
            # chunks whose text mentions the capability label.
            per_product_count: dict[str, int] = {}
            holders = [
                p for p in product_defs
                if cap_id in p.includes_capabilities
            ]
            for p in holders:
                count = self._count_matching_chunks(p.id, cap)
                if count > 0:
                    per_product_count[p.id] = count
            if per_product_count:
                evidenced.append(EvidencedCapability(
                    capability_id=cap.id,
                    capability_label_en=cap.label_en,
                    capability_label_pl=cap.label_pl,
                    products=tuple(per_product_count.keys()),
                    chunk_count_by_product=per_product_count,
                ))
            else:
                unevidenced.append(cap)

        return CapabilityResolution(
            evidenced=evidenced, unevidenced=unevidenced,
        )

    def _count_matching_chunks(
        self, product_id: str, cap: CapabilityDefinition,
    ) -> int:
        """Number of chunks for this product whose text contains the
        capability label (EN or PL), case-insensitive substring."""
        haystack_terms = [cap.label_en.lower(), cap.label_pl.lower()]
        # Strip parenthetical glosses so "(NGAV + EDR)" doesn't dominate.
        # Materialize the stripped list BEFORE extending to avoid
        # iterating-while-mutating (which would loop forever).
        stripped = [t.split("(")[0].strip() for t in haystack_terms]
        haystack_terms.extend(stripped)
        haystack_terms = list({t for t in haystack_terms if t})

        # Cache full chunk list per resolve() — small corpora only.
        if not hasattr(self, "_chunk_cache"):
            self._chunk_cache = list(self.manifest.iter_chunks())
        count = 0
        for ch in self._chunk_cache:
            if ch.product_id != product_id:
                continue
            text = ch.text.lower()
            if any(term in text for term in haystack_terms):
                count += 1
        return count
