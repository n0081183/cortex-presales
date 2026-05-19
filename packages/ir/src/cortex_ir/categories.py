"""Generation categories.

A *category* is an RFP cut over the capability ontology. Each category
groups one or more capabilities and supplies templates for drafting
atomic, testable requirement text in EN and PL.

Categories are loaded from corpus/categories/*.yaml. They are
deliberately small: 3-6 capabilities, 2-4 templates per language.
A template uses one slot: `{capability}` substituted with the
locale-appropriate label.

Categories are NOT capabilities. They cluster capabilities by RFP
section ("SIEM capabilities", "Endpoint protection") so the user can
ask for "10 requirements about SIEM" and the generator knows which
capabilities to draw from.
"""
from __future__ import annotations

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cortex_ir.types import CapabilityId


class CategoryDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$", min_length=2)
    label_en: str = Field(min_length=1)
    label_pl: str = Field(min_length=1)
    capabilities: list[CapabilityId] = Field(min_length=1)
    templates_en: list[str] = Field(min_length=1)
    templates_pl: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _templates_have_capability_slot(self) -> Self:
        for tmpl in self.templates_en + self.templates_pl:
            if "{capability}" not in tmpl:
                raise ValueError(
                    f"template missing {{capability}} slot in "
                    f"category {self.id!r}: {tmpl!r}"
                )
        return self


class CategoryCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(default=1, ge=1)
    categories: list[CategoryDefinition] = Field(min_length=1)

    @model_validator(mode="after")
    def _no_dup_ids(self) -> Self:
        ids = [c.id for c in self.categories]
        dups = sorted({i for i in ids if ids.count(i) > 1})
        if dups:
            raise ValueError(f"duplicate category ids: {dups}")
        return self

    def get(self, category_id: str) -> CategoryDefinition:
        for c in self.categories:
            if c.id == category_id:
                return c
        raise KeyError(f"unknown category: {category_id!r}")

    def ids(self) -> list[str]:
        return [c.id for c in self.categories]
