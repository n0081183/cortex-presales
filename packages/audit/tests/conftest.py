from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
STATE_SQL = REPO_ROOT / "packages/audit/src/cortex_audit/schema/state.sql"
AUDIT_SQL = REPO_ROOT / "packages/audit/src/cortex_audit/schema/audit.sql"


@pytest.fixture()
def state_db(tmp_path: Path) -> Path:
    return tmp_path / "state.sqlite"


@pytest.fixture()
def audit_db(tmp_path: Path) -> Path:
    return tmp_path / "audit.sqlite"


@pytest.fixture()
def state_schema() -> Path:
    return STATE_SQL


@pytest.fixture()
def audit_schema() -> Path:
    return AUDIT_SQL
