"""Load corpus/aliases.yaml into a validated AliasMap."""
from __future__ import annotations

from pathlib import Path

import yaml

from cortex_ir.aliases import AliasMap


def load_aliases(path: Path) -> AliasMap:
    if not path.exists():
        raise FileNotFoundError(f"aliases not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"aliases file is not a mapping: {path}")
    return AliasMap.model_validate(raw)
