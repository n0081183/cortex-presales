"""Load corpus/categories/*.yaml into CategoryCatalog."""
from __future__ import annotations

from pathlib import Path

import yaml

from cortex_ir.categories import CategoryCatalog


def load_categories(path: Path) -> CategoryCatalog:
    if not path.exists():
        raise FileNotFoundError(f"category catalog not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"category file is not a mapping: {path}")
    return CategoryCatalog.model_validate(raw)
