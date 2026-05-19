"""ManifestStore on corpus/manifest.sqlite."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Self

from cortex_audit._base import SqliteRepository
from cortex_ir.bundle import IndexBundleManifest
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord, DocumentState
from cortex_ir.types import BundleId, ChunkId, ProductId, PublicationId, utcnow


def _parse(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


class ManifestStore(SqliteRepository):
    @classmethod
    def open(cls, db_path: Path, schema_sql_path: Path) -> Self:
        return cls(db_path, schema_sql_path.read_text(encoding="utf-8"))

    def upsert_document(self, doc: DocumentRecord) -> DocumentRecord:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO documents (publication_id, product_id, title, "
                "source_url, local_path, last_tech_change, content_sha256, state, "
                "error_message, last_synced_at, last_parsed_at, last_indexed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(publication_id) DO UPDATE SET "
                "  product_id = excluded.product_id, "
                "  title = excluded.title, "
                "  source_url = excluded.source_url, "
                "  local_path = excluded.local_path, "
                "  last_tech_change = excluded.last_tech_change, "
                "  content_sha256 = excluded.content_sha256, "
                "  state = excluded.state, "
                "  error_message = excluded.error_message, "
                "  last_synced_at = excluded.last_synced_at, "
                "  last_parsed_at = COALESCE(excluded.last_parsed_at, documents.last_parsed_at), "
                "  last_indexed_at = COALESCE(excluded.last_indexed_at, documents.last_indexed_at)",
                (
                    doc.publication_id, doc.product_id, doc.title,
                    str(doc.source_url), doc.local_path,
                    doc.last_tech_change.isoformat() if doc.last_tech_change else None,
                    doc.content_sha256, doc.state, doc.error_message,
                    doc.last_synced_at.isoformat(),
                    doc.last_parsed_at.isoformat() if doc.last_parsed_at else None,
                    doc.last_indexed_at.isoformat() if doc.last_indexed_at else None,
                ),
            )
        return doc

    def get_document(self, publication_id: PublicationId) -> DocumentRecord | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE publication_id = ?",
                (publication_id,),
            ).fetchone()
            return self._to_doc(row) if row else None

    def list_documents(
        self,
        product_id: ProductId | None = None,
        state: DocumentState | None = None,
    ) -> list[DocumentRecord]:
        sql = "SELECT * FROM documents"
        params: list = []
        clauses: list[str] = []
        if product_id is not None:
            clauses.append("product_id = ?")
            params.append(product_id)
        if state is not None:
            clauses.append("state = ?")
            params.append(state)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY publication_id"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._to_doc(r) for r in rows]

    def count_documents(self, product_id: ProductId | None = None) -> int:
        with self.connect() as conn:
            if product_id is None:
                r = conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()
            else:
                r = conn.execute(
                    "SELECT COUNT(*) AS n FROM documents WHERE product_id = ?",
                    (product_id,),
                ).fetchone()
        return int(r["n"])

    def upsert_chunks(self, chunks: Iterable[Chunk]) -> int:
        rows = list(chunks)
        if not rows:
            return 0
        with self.transaction() as conn:
            conn.executemany(
                "INSERT INTO chunks (chunk_id, publication_id, topic_id, "
                "product_id, source_url, breadcrumb_json, language, text, "
                "char_offset_start, char_offset_end, content_sha256, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(chunk_id) DO NOTHING",
                [
                    (
                        c.chunk_id, c.publication_id, c.topic_id, c.product_id,
                        str(c.source_url), json.dumps(c.breadcrumb),
                        c.language, c.text,
                        c.char_offset_start, c.char_offset_end,
                        c.content_sha256, c.created_at.isoformat(),
                    )
                    for c in rows
                ],
            )
        return len(rows)

    def get_chunk(self, chunk_id: ChunkId) -> Chunk | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chunks WHERE chunk_id = ?", (chunk_id,),
            ).fetchone()
            return self._to_chunk(row) if row else None

    def get_chunks(self, chunk_ids: list[ChunkId]) -> dict[ChunkId, Chunk]:
        """Batched chunk fetch (Wave A #8): one SQL query for N ids."""
        if not chunk_ids:
            return {}
        # SQLite has a default variable limit; chunk into batches of 500 to be safe.
        out: dict[ChunkId, Chunk] = {}
        BATCH = 500
        with self.connect() as conn:
            for i in range(0, len(chunk_ids), BATCH):
                batch = chunk_ids[i:i + BATCH]
                placeholders = ",".join("?" * len(batch))
                sql = f"SELECT * FROM chunks WHERE chunk_id IN ({placeholders})"
                for row in conn.execute(sql, tuple(batch)):
                    chunk = self._to_chunk(row)
                    out[chunk.chunk_id] = chunk
        return out

    def count_chunks(self) -> int:
        with self.connect() as conn:
            return int(conn.execute(
                "SELECT COUNT(*) AS n FROM chunks"
            ).fetchone()["n"])

    def iter_chunks(self) -> list[Chunk]:
        """Wave C: enumerate all chunks for replay. Loads into memory;
        callers replay one run at a time so the working-set is bounded."""
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM chunks").fetchall()
        return [self._to_chunk(r) for r in rows]

    def delete_chunks_for_publication(self, publication_id: PublicationId) -> int:
        with self.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM chunks WHERE publication_id = ?", (publication_id,),
            )
            return cur.rowcount

    def insert_bundle(self, manifest: IndexBundleManifest) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO bundles (bundle_id, embedding_model_id, "
                "embedding_model_sha, chunker_version, ir_version, rules_version, "
                "ontology_version, aliases_version, chunk_count, document_count, "
                "built_at, installed_at, active, bundle_sha256) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?)",
                (
                    manifest.bundle_id, manifest.embedding_model_id,
                    manifest.embedding_model_sha, manifest.chunker_version,
                    manifest.ir_version, manifest.rules_version,
                    manifest.ontology_version, manifest.aliases_version,
                    manifest.chunk_count, manifest.document_count,
                    manifest.built_at.isoformat(), None,
                    manifest.bundle_sha256,
                ),
            )

    def activate_bundle(self, bundle_id: BundleId) -> None:
        now_iso = utcnow().isoformat()
        with self.transaction() as conn:
            conn.execute("UPDATE bundles SET active = 0")
            cur = conn.execute(
                "UPDATE bundles SET active = 1, "
                "installed_at = COALESCE(installed_at, ?) WHERE bundle_id = ?",
                (now_iso, bundle_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"bundle not found: {bundle_id}")

    def active_bundle(self) -> IndexBundleManifest | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM bundles WHERE active = 1 LIMIT 1",
            ).fetchone()
        return self._to_bundle(row) if row else None

    @staticmethod
    def _to_doc(row: sqlite3.Row) -> DocumentRecord:
        return DocumentRecord(
            publication_id=row["publication_id"],
            product_id=row["product_id"],
            title=row["title"],
            source_url=row["source_url"],
            local_path=row["local_path"],
            last_tech_change=_parse(row["last_tech_change"]),
            content_sha256=row["content_sha256"],
            state=row["state"],
            error_message=row["error_message"],
            last_synced_at=_parse(row["last_synced_at"]),
            last_parsed_at=_parse(row["last_parsed_at"]),
            last_indexed_at=_parse(row["last_indexed_at"]),
        )

    @staticmethod
    def _to_chunk(row: sqlite3.Row) -> Chunk:
        return Chunk(
            chunk_id=row["chunk_id"],
            publication_id=row["publication_id"],
            topic_id=row["topic_id"],
            product_id=row["product_id"],
            source_url=row["source_url"],
            breadcrumb=json.loads(row["breadcrumb_json"]),
            language=row["language"],
            text=row["text"],
            char_offset_start=row["char_offset_start"],
            char_offset_end=row["char_offset_end"],
            content_sha256=row["content_sha256"],
            created_at=_parse(row["created_at"]),
        )

    @staticmethod
    def _to_bundle(row: sqlite3.Row) -> IndexBundleManifest:
        return IndexBundleManifest(
            bundle_id=row["bundle_id"],
            embedding_model_id=row["embedding_model_id"],
            embedding_model_sha=row["embedding_model_sha"],
            chunker_version=row["chunker_version"],
            ir_version=row["ir_version"],
            rules_version=row["rules_version"],
            ontology_version=row["ontology_version"],
            aliases_version=row["aliases_version"],
            chunk_count=row["chunk_count"],
            document_count=row["document_count"],
            built_at=_parse(row["built_at"]),
            bundle_sha256=row["bundle_sha256"],
        )
