"""Product ontology schema. Validates corpus/ontology/cortex.yaml."""
from __future__ import annotations

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cortex_ir.types import CapabilityId, ProductId
from cortex_ir.version import ONTOLOGY_VERSION


class _Labeled(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label_en: str = Field(min_length=1)
    label_pl: str = Field(min_length=1)


class VersionDimension(_Labeled):
    examples: list[str] = Field(default_factory=list)


class CapabilityDefinition(_Labeled):
    id: CapabilityId


class ProductTier(_Labeled):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")


class ProductDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: ProductId
    label_en: str = Field(min_length=1)
    label_pl: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    docs_dir: str = Field(min_length=1,
                          description="Output dir name from cortex-docs-sync.")
    parent: ProductId | None = None
    tiers: list[ProductTier] = Field(default_factory=list)
    submodules: list[str] = Field(default_factory=list)
    includes_capabilities: list[CapabilityId] = Field(default_factory=list)
    version_dimensions: list[str] = Field(default_factory=list)


class BundleDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label_en: str = Field(min_length=1)
    label_pl: str = Field(min_length=1)
    includes_products: list[ProductId] = Field(default_factory=list)
    includes_capabilities: list[CapabilityId] = Field(default_factory=list)


class ProductOntology(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(default=ONTOLOGY_VERSION, ge=1)
    products: list[ProductDefinition] = Field(min_length=1)
    bundles: list[BundleDefinition] = Field(default_factory=list)
    capabilities: list[CapabilityDefinition] = Field(default_factory=list)
    version_dimensions: dict[str, VersionDimension] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_refs(self) -> Self:
        pids = {p.id for p in self.products}
        cids = {c.id for c in self.capabilities}

        # Duplicate ids
        ids_list = [p.id for p in self.products]
        dups = sorted({i for i in ids_list if ids_list.count(i) > 1})
        if dups:
            raise ValueError(f"duplicate product ids: {dups}")

        for p in self.products:
            if p.parent is not None and p.parent not in pids:
                raise ValueError(f"product {p.id!r} parent {p.parent!r} not in ontology")
            unknown = [c for c in p.includes_capabilities if c not in cids]
            if unknown:
                raise ValueError(f"product {p.id!r} references unknown capabilities: {unknown}")
        for b in self.bundles:
            unk_p = [pid for pid in b.includes_products if pid not in pids]
            if unk_p:
                raise ValueError(f"bundle {b.id!r} references unknown products: {unk_p}")
            unk_c = [cid for cid in b.includes_capabilities if cid not in cids]
            if unk_c:
                raise ValueError(f"bundle {b.id!r} references unknown capabilities: {unk_c}")
        return self

    def product(self, product_id: str) -> ProductDefinition:
        for p in self.products:
            if p.id == product_id:
                return p
        raise KeyError(f"unknown product: {product_id!r}")

    def product_ids(self) -> list[str]:
        return [p.id for p in self.products]
