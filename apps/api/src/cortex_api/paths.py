"""Computed storage paths."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cortex_api._repo import repo_root
from cortex_api.config import Settings


@dataclass(frozen=True)
class StoragePaths:
    data_root: Path
    corpus_docs: Path
    index_dir: Path
    index_previous_dir: Path
    models_dir: Path
    exports_dir: Path
    state_db: Path
    audit_db: Path
    manifest_db: Path

    ontology_yaml: Path
    aliases_yaml: Path
    rules_dir: Path

    state_schema_sql: Path
    audit_schema_sql: Path
    manifest_schema_sql: Path

    @classmethod
    def from_settings(cls, settings: Settings) -> "StoragePaths":
        data = settings.paths.data_root.expanduser().resolve()
        repo = repo_root()
        return cls(
            data_root=data,
            corpus_docs=data / "corpus" / "cortex_docs",
            index_dir=data / "index",
            index_previous_dir=data / "index.previous",
            models_dir=data / "models",
            exports_dir=data / "exports",
            state_db=data / "state.sqlite",
            audit_db=data / "audit.sqlite",
            manifest_db=data / "corpus" / "manifest.sqlite",
            ontology_yaml=repo / "corpus" / "ontology" / "cortex.yaml",
            aliases_yaml=repo / "corpus" / "aliases.yaml",
            rules_dir=repo / "corpus" / "rules",
            state_schema_sql=repo / "packages/audit/src/cortex_audit/schema/state.sql",
            audit_schema_sql=repo / "packages/audit/src/cortex_audit/schema/audit.sql",
            manifest_schema_sql=repo / "packages/corpus/src/cortex_corpus/schema/manifest.sql",
        )

    def ensure_directories(self) -> None:
        for d in (
            self.data_root, self.corpus_docs, self.index_dir,
            self.models_dir, self.exports_dir, self.manifest_db.parent,
        ):
            d.mkdir(parents=True, exist_ok=True)
