import pytest
from pydantic import ValidationError

from cortex_ir.bundle import IndexBundleManifest
from cortex_ir.types import utcnow
from cortex_ir.version import (
    ALIASES_VERSION, CHUNKER_VERSION, IR_VERSION,
    ONTOLOGY_VERSION, RULES_VERSION,
)


def _ok():
    return IndexBundleManifest(
        bundle_id="2026-05-17-xsiam",
        embedding_model_id="BAAI/bge-m3",
        embedding_model_sha="a"*64,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
        rules_version=RULES_VERSION, ontology_version=ONTOLOGY_VERSION,
        aliases_version=ALIASES_VERSION,
        chunk_count=100, document_count=10, built_at=utcnow(),
    )


def test_compatible_bundle():
    ok, issues = _ok().is_compatible()
    assert ok and issues == []


def test_incompatible_chunker_version_flagged():
    b = _ok().model_copy(update={"chunker_version": CHUNKER_VERSION + 99})
    ok, issues = b.is_compatible()
    assert not ok and any("chunker_version" in i for i in issues)


def test_documents_without_chunks_rejected():
    with pytest.raises(ValidationError):
        IndexBundleManifest(
            bundle_id="x", embedding_model_id="m",
            embedding_model_sha="a"*64,
            chunker_version=1, ir_version=1, rules_version=1,
            ontology_version=1, aliases_version=1,
            chunk_count=0, document_count=5, built_at=utcnow(),
        )
