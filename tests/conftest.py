"""Shared fixtures for cross-package integration tests."""
from __future__ import annotations

import os
from collections.abc import Iterator

import pytest


@pytest.fixture(scope="session", autouse=True)
def _offline_by_default() -> Iterator[None]:
    """Force offline mode for the whole test run unless explicitly overridden."""
    if "CORTEX_NETWORK__ALLOW_ONLINE" not in os.environ:
        os.environ["CORTEX_NETWORK__ALLOW_ONLINE"] = "false"
    yield
