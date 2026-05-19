from pathlib import Path

from cortex_corpus.manifest import ManifestStore
from cortex_ir.bundle import IndexBundleManifest
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow
from cortex_ir.version import (
    ALIASES_VERSION, CHUNKER_VERSION, IR_VERSION,
    ONTOLOGY_VERSION, RULES_VERSION,
)


def _doc() -> DocumentRecord:
    return DocumentRecord(
        publication_id="pub-1", product_id="xsiam",
        title="XSIAM docs",
        source_url="https://docs-cortex.paloaltonetworks.com/r/abc",
        local_path="xsiam/pub-1.html", state="synced",
        last_synced_at=utcnow(),
    )


def _chunk(idx: int = 0) -> Chunk:
    text = f"chunk {idx}"
    return Chunk(
        chunk_id=Chunk.compute_id(publication_id="pub-1", topic_id="t",
                                  char_offset_start=idx*10, char_offset_end=idx*10+5,
                                  text=text),
        publication_id="pub-1", topic_id="t", product_id="xsiam",
        source_url="https://docs-cortex.paloaltonetworks.com/r/abc",
        language="en", text=text,
        char_offset_start=idx*10, char_offset_end=idx*10+5,
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(),
    )


def test_document_upsert_idempotent(manifest_db: Path, manifest_schema: Path):
    store = ManifestStore.open(manifest_db, manifest_schema)
    store.upsert_document(_doc())
    store.upsert_document(_doc())
    assert store.count_documents() == 1


def test_chunks_upsert_dedup_by_id(manifest_db, manifest_schema):
    store = ManifestStore.open(manifest_db, manifest_schema)
    store.upsert_document(_doc())
    store.upsert_chunks([_chunk(0), _chunk(1)])
    store.upsert_chunks([_chunk(0)])
    assert store.count_chunks() == 2


def test_delete_chunks_cascade(manifest_db, manifest_schema):
    store = ManifestStore.open(manifest_db, manifest_schema)
    store.upsert_document(_doc())
    store.upsert_chunks([_chunk(i) for i in range(5)])
    deleted = store.delete_chunks_for_publication("pub-1")
    assert deleted == 5
    assert store.count_chunks() == 0


def test_bundle_activation(manifest_db, manifest_schema):
    store = ManifestStore.open(manifest_db, manifest_schema)
    base = dict(
        embedding_model_id="BAAI/bge-m3",
        embedding_model_sha="a"*64,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
        rules_version=RULES_VERSION, ontology_version=ONTOLOGY_VERSION,
        aliases_version=ALIASES_VERSION,
        chunk_count=10, document_count=1, built_at=utcnow(),
    )
    store.insert_bundle(IndexBundleManifest(bundle_id="b1", **base))
    store.insert_bundle(IndexBundleManifest(bundle_id="b2", **base))
    store.activate_bundle("b1")
    assert store.active_bundle().bundle_id == "b1"
    store.activate_bundle("b2")
    assert store.active_bundle().bundle_id == "b2"
