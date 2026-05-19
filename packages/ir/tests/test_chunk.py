import pytest
from pydantic import ValidationError

from cortex_ir.chunk import Chunk
from cortex_ir.types import utcnow


def test_chunk_id_deterministic():
    args = dict(publication_id="pub-1", topic_id="t-1",
                char_offset_start=0, char_offset_end=100, text="hello world")
    a = Chunk.compute_id(**args)
    b = Chunk.compute_id(**args)
    assert a == b
    assert a != Chunk.compute_id(**{**args, "text": "hello WORLD"})


def test_chunk_round_trip():
    text = "Cortex XSIAM provides UEBA."
    args = dict(publication_id="pub-1", topic_id="t-1",
                char_offset_start=0, char_offset_end=len(text), text=text)
    chunk = Chunk(
        chunk_id=Chunk.compute_id(**args),
        publication_id="pub-1", topic_id="t-1", product_id="xsiam",
        source_url="https://docs-cortex.paloaltonetworks.com/r/abc",
        breadcrumb=["XSIAM", "Overview"],
        language="en", text=text,
        char_offset_start=0, char_offset_end=len(text),
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(),
    )
    back = Chunk.model_validate_json(chunk.model_dump_json())
    assert back == chunk


def test_chunk_rejects_zero_length_offsets():
    with pytest.raises(ValidationError):
        Chunk(
            chunk_id="a"*64, publication_id="p", topic_id="t",
            product_id="xsiam", source_url="https://x.test",
            language="en", text="x",
            char_offset_start=5, char_offset_end=5,
            content_sha256="a"*64, created_at=utcnow(),
        )
