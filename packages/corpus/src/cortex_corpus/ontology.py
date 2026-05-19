"""Load corpus/ontology/cortex.yaml into a validated ProductOntology."""
from __future__ import annotations

from pathlib import Path

import yaml

from cortex_ir.ontology import ProductOntology


def load_ontology(path: Path) -> ProductOntology:
    if not path.exists():
        raise FileNotFoundError(f"ontology not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"ontology file is not a mapping: {path}")
    return ProductOntology.model_validate(raw)
