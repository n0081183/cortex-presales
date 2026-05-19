"""PL ↔ EN ↔ Cortex alias map. Loaded from corpus/aliases.yaml."""
from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cortex_ir.types import Locale
from cortex_ir.version import ALIASES_VERSION

# A cluster is either a CAPABILITY (a domain concept the system can be
# asked about, e.g. ueba, edr, broker_vm) or a PREDICATE hint (a way
# support is delivered, e.g. native_support, integration_required,
# bundle). Stage 7 capability resolution uses this discriminator to
# decide whether a cluster is a valid answer to "what is this claim
# ABOUT" — only capability clusters are.  See ADR / Wave B notes.
ClusterType = Literal["capability", "predicate"]


class AliasCluster(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    type: ClusterType
    en: list[str] = Field(default_factory=list)
    pl: list[str] = Field(default_factory=list)
    vendor_marketing: list[str] = Field(default_factory=list)
    note: str | None = None


class AliasMap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=ALIASES_VERSION, ge=1)
    clusters: list[AliasCluster] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_unique(self) -> Self:
        cs = [c.canonical for c in self.clusters]
        dups = sorted({c for c in cs if cs.count(c) > 1})
        if dups:
            raise ValueError(f"duplicate canonical terms: {dups}")
        return self

    def resolve(self, term: str, locale: Locale | None = None) -> str | None:
        needle = term.strip().lower()
        for c in self.clusters:
            haystacks: list[str] = [c.canonical]
            if locale in (None, "en"):
                haystacks += c.en + c.vendor_marketing
            if locale in (None, "pl"):
                haystacks += c.pl
            if any(needle == h.lower() for h in haystacks):
                return c.canonical
        return None

    def canonicals(self) -> list[str]:
        return [c.canonical for c in self.clusters]
