-- manifest.sqlite: documents + chunks + bundles.

CREATE TABLE IF NOT EXISTS schema_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schema_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    publication_id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL,
    title TEXT NOT NULL,
    source_url TEXT NOT NULL,
    local_path TEXT NOT NULL,
    last_tech_change TEXT,
    content_sha256 TEXT,
    state TEXT NOT NULL CHECK (state IN ('synced','parsed','indexed','error')),
    error_message TEXT,
    last_synced_at TEXT NOT NULL,
    last_parsed_at TEXT,
    last_indexed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_documents_product ON documents(product_id);
CREATE INDEX IF NOT EXISTS idx_documents_state   ON documents(state);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY,
    publication_id TEXT NOT NULL REFERENCES documents(publication_id) ON DELETE CASCADE,
    topic_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    source_url TEXT NOT NULL,
    breadcrumb_json TEXT NOT NULL DEFAULT '[]',
    language TEXT NOT NULL CHECK (language IN ('en','pl')),
    text TEXT NOT NULL,
    char_offset_start INTEGER NOT NULL CHECK (char_offset_start >= 0),
    char_offset_end   INTEGER NOT NULL CHECK (char_offset_end > char_offset_start),
    content_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_publication ON chunks(publication_id);
CREATE INDEX IF NOT EXISTS idx_chunks_topic       ON chunks(publication_id, topic_id);
CREATE INDEX IF NOT EXISTS idx_chunks_product     ON chunks(product_id);

CREATE TABLE IF NOT EXISTS bundles (
    bundle_id TEXT PRIMARY KEY,
    embedding_model_id TEXT NOT NULL,
    embedding_model_sha TEXT NOT NULL,
    chunker_version INTEGER NOT NULL,
    ir_version INTEGER NOT NULL,
    rules_version INTEGER NOT NULL,
    ontology_version INTEGER NOT NULL,
    aliases_version INTEGER NOT NULL,
    chunk_count INTEGER NOT NULL CHECK (chunk_count >= 0),
    document_count INTEGER NOT NULL CHECK (document_count >= 0),
    built_at TEXT NOT NULL,
    installed_at TEXT,
    active INTEGER NOT NULL DEFAULT 0 CHECK (active IN (0,1)),
    bundle_sha256 TEXT
);
CREATE INDEX IF NOT EXISTS idx_bundles_active ON bundles(active);
CREATE UNIQUE INDEX IF NOT EXISTS uq_bundles_one_active
    ON bundles(active) WHERE active = 1;
