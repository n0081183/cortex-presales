from datetime import datetime, timezone

import pytest

from cortex_ir.types import utcnow


@pytest.fixture()
def now() -> datetime:
    return utcnow()


@pytest.fixture()
def fixed_utc() -> datetime:
    return datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
