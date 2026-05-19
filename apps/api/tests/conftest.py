import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session", autouse=True)
def _offline() -> Iterator[None]:
    os.environ["CORTEX_NETWORK__ALLOW_ONLINE"] = "false"
    yield


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("CORTEX_PATHS__DATA_ROOT", str(data))
    from cortex_api.config import get_settings
    get_settings.cache_clear()
    from cortex_api.main import create_app
    with TestClient(create_app()) as c:
        yield c
