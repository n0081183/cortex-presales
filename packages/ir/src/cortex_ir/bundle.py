"""Index bundle manifest. Compatibility gate for index install."""
from __future__ import annotations

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cortex_ir.types import BundleId, Sha256Hex, UtcDatetime
from cortex_ir.version import (
    ALIASES_VERSION, CHUNKER_VERSION, IR_VERSION,
    ONTOLOGY_VERSION, RULES_VERSION,
)


class IndexBundleManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    bundle_id: BundleId
    embedding_model_id: str = Field(min_length=1)
    embedding_model_sha: Sha256Hex
    chunker_version: int = Field(ge=1)
    ir_version: int = Field(ge=1)
    rules_version: int = Field(ge=1)
    ontology_version: int = Field(ge=1)
    aliases_version: int = Field(ge=1)
    chunk_count: int = Field(ge=0)
    document_count: int = Field(ge=0)
    built_at: UtcDatetime
    bundle_sha256: Sha256Hex | None = None

    @model_validator(mode="after")
    def _coherent_counts(self) -> Self:
        if self.document_count > 0 and self.chunk_count == 0:
            raise ValueError("bundle claims documents but no chunks")
        return self

    def is_compatible(self) -> tuple[bool, list[str]]:
        """Refuse incompatible bundles at install time."""
        issues: list[str] = []
        expected = {
            "ir_version":       (self.ir_version,       IR_VERSION),
            "chunker_version":  (self.chunker_version,  CHUNKER_VERSION),
            "rules_version":    (self.rules_version,    RULES_VERSION),
            "ontology_version": (self.ontology_version, ONTOLOGY_VERSION),
            "aliases_version":  (self.aliases_version,  ALIASES_VERSION),
        }
        for name, (have, want) in expected.items():
            if have != want:
                issues.append(f"{name}: bundle={have} expected={want}")
        return (not issues, issues)
