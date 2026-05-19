from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
MANIFEST_SQL = REPO_ROOT / "packages/corpus/src/cortex_corpus/schema/manifest.sql"


@pytest.fixture()
def manifest_db(tmp_path: Path) -> Path:
    return tmp_path / "manifest.sqlite"


@pytest.fixture()
def manifest_schema() -> Path:
    return MANIFEST_SQL
