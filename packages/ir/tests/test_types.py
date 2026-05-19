from datetime import datetime, timezone

import pytest
from pydantic import BaseModel, ValidationError

from cortex_ir.types import (
    Locale, ProductId, RunId, Sha256Hex, UtcDatetime,
    new_run_id, new_session_id, utcnow,
)


class _Wrap(BaseModel):
    pid: ProductId
    sha: Sha256Hex
    rid: RunId
    when: UtcDatetime


def test_valid_types_accept_canonical_values():
    w = _Wrap(pid="xsiam", sha="a"*64, rid="b"*32,
              when=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert w.pid == "xsiam"
    assert len(w.sha) == 64


@pytest.mark.parametrize("field,bad", [
    ("pid", "Xsiam"), ("pid", "1xsiam"), ("pid", ""),
    ("sha", "0"*63), ("sha", "G"*64), ("rid", "0"*31),
])
def test_rejects_invalid_patterns(field, bad):
    kwargs = {"pid": "xsiam", "sha": "a"*64, "rid": "b"*32,
              "when": datetime(2026, 1, 1, tzinfo=timezone.utc)}
    kwargs[field] = bad
    with pytest.raises(ValidationError):
        _Wrap(**kwargs)


def test_utc_datetime_rejects_naive():
    with pytest.raises(ValidationError):
        _Wrap(pid="x", sha="a"*64, rid="b"*32, when=datetime(2026, 1, 1))


def test_id_generators_unique_32hex():
    ids = {new_run_id() for _ in range(100)}
    assert len(ids) == 100
    assert all(len(i) == 32 for i in ids)
    assert new_session_id() != new_session_id()


def test_utcnow_is_aware_utc():
    assert utcnow().tzinfo == timezone.utc


@pytest.mark.parametrize("loc", ["en", "pl"])
def test_locale_literal(loc: Locale):
    assert loc in ("en", "pl")
