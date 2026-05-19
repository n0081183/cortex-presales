"""Lazy singletons for the running app, including the VerifyEngine."""
from __future__ import annotations

from cortex_audit.sessions import SessionStore
from cortex_audit.sync_log import SyncLog
from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import load_ontology
from cortex_indexstore.inmemory import (
    InMemoryDense, InMemoryIndex, InMemoryLexical, KeywordReranker,
)
from cortex_ir.aliases import AliasMap
from cortex_ir.ontology import ProductOntology
from cortex_pipeline.orchestrator import VerifyConfig, VerifyEngine

from cortex_api.config import Settings
from cortex_api.paths import StoragePaths


class AppState:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.paths = StoragePaths.from_settings(settings)
        self.paths.ensure_directories()

        self.ontology: ProductOntology = load_ontology(self.paths.ontology_yaml)
        self.aliases: AliasMap = load_aliases(self.paths.aliases_yaml)

        self.sessions = SessionStore.open(
            self.paths.state_db, self.paths.state_schema_sql,
        )
        self.sync_log = SyncLog.open(
            self.paths.state_db, self.paths.state_schema_sql,
        )
        self.audit_writer = AuditWriter.open(
            self.paths.audit_db, self.paths.audit_schema_sql,
        )
        self.manifest = ManifestStore.open(
            self.paths.manifest_db, self.paths.manifest_schema_sql,
        )

        # In-memory index. Production swaps to LanceDB + tantivy.
        self.index = InMemoryIndex()
        self.dense = InMemoryDense(idx=self.index)
        self.lexical = InMemoryLexical(idx=self.index)
        self.reranker = KeywordReranker()

        self.verify_engine = VerifyEngine(
            ontology=self.ontology,
            aliases=self.aliases,
            dense=self.dense,
            lexical=self.lexical,
            reranker=self.reranker,
            manifest=self.manifest,
            audit=self.audit_writer,
            config=VerifyConfig(
                top_k_dense=settings.retrieval.top_k_dense,
                top_k_lexical=settings.retrieval.top_k_lexical,
                rerank_top_k=settings.retrieval.rerank_top_k,
                rrf_k=settings.retrieval.rrf_k,
                confidence_inconclusive_below=settings.verdict.confidence_downgrade_threshold,
            ),
        )
