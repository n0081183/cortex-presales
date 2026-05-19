"""Wave A #8: ManifestStore.get_chunks does a single SQL round-trip."""
import sqlite3
from pathlib import Path

import pytest

from cortex_corpus.manifest import ManifestStore
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture()
def store(tmp_path: Path) -> ManifestStore:
    db = tmp_path / "manifest.sqlite"
    schema = REPO_ROOT / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
    s = ManifestStore.open(db, schema)
    s.upsert_document(DocumentRecord(
        publication_id="p", product_id="xsiam",
        title="t", source_url="https://x/p",
        local_path="p.html", state="indexed",
        last_synced_at=utcnow(),
    ))
    chunks = []
    for i in range(100):
        text = f"chunk number {i} about xsiam"
        chunks.append(Chunk(
            chunk_id=Chunk.compute_id(publication_id="p", topic_id="t",
                                      char_offset_start=i*100,
                                      char_offset_end=i*100+len(text),
                                      text=text),
            publication_id="p", topic_id="t", product_id="xsiam",
            source_url="https://x/p",
            language="en", text=text,
            char_offset_start=i*100, char_offset_end=i*100+len(text),
            content_sha256=Chunk.compute_content_sha(text),
            created_at=utcnow(), breadcrumb=["XSIAM"],
        ))
    s.upsert_chunks(chunks)
    return s


def test_get_chunks_returns_all_requested(store: ManifestStore):
    # Get the chunk IDs first
    docs = store.list_documents()
    assert len(docs) == 1
    # Pull chunk IDs by querying directly (test infra only).
    with store.connect() as conn:
        ids = [row["chunk_id"] for row in conn.execute(
            "SELECT chunk_id FROM chunks"
        )]
    assert len(ids) == 100
    got = store.get_chunks(ids)
    assert len(got) == 100
    for cid in ids:
        assert cid in got


def test_get_chunks_empty_input_returns_empty_dict(store: ManifestStore):
    assert store.get_chunks([]) == {}


def test_get_chunks_uses_one_query_per_batch(store: ManifestStore, monkeypatch):
    """100 ids should execute a single SELECT statement (one batch).

    We spy on sqlite3.Connection.execute at the class level since the
    store's `connect` is a contextmanager-wrapped method and instance-
    level monkeypatching of it is not supported.
    """
    with store.connect() as conn:
        ids = [row["chunk_id"] for row in conn.execute(
            "SELECT chunk_id FROM chunks"
        )]

    queries: list[str] = []
    real_connect = sqlite3.connect
    def _traced_sqlite_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(lambda sql: queries.append(sql))
        return conn
    monkeypatch.setattr(sqlite3, "connect", _traced_sqlite_connect)

    store.get_chunks(ids)

    select_chunks = [
        q for q in queries
        if q.strip().upper().startswith("SELECT") and "FROM chunks" in q
    ]
    assert len(select_chunks) == 1, (
        f"expected 1 SELECT against chunks for 100 ids (one batch), "
        f"got {len(select_chunks)}"
    )
