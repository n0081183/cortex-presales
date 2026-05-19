"""Shared product-detection helpers.

Both `segment.py` (extraction-time scope hint) and `batch.py` (runtime
fallback inference from requirement text) need to detect Cortex
product mentions in arbitrary text. The detection rules are the same;
the difference is what they scan over.

This module factors out:
  - loading product terms from corpus/ontology/cortex.yaml
  - word-boundary-aware product detection in a text span

So both call sites stay in sync when the ontology evolves.
"""
from __future__ import annotations

import functools
import re
from pathlib import Path

import yaml


def _ontology_path() -> Path:
    # packages/intake/src/cortex_intake/_ontology.py
    # parents[4] = repo root
    return Path(__file__).resolve().parents[4] / "corpus" / "ontology" / "cortex.yaml"


@functools.cache
def known_products() -> list[tuple[str, list[str]]]:
    """Return [(product_id, [aliases…])] from the configured ontology.

    Cached on first call — the ontology file is static at runtime.
    Aliases include the product_id itself plus label_en, label_pl,
    and any explicit aliases entries.
    """
    path = _ontology_path()
    if not path.exists():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: list[tuple[str, list[str]]] = []
    for p in raw.get("products", []):
        pid = p.get("id")
        if not pid:
            continue
        terms = [pid]
        for k in ("label_en", "label_pl"):
            v = p.get(k)
            if v:
                terms.append(v)
        terms.extend(p.get("aliases", []))
        out.append((pid, terms))
    return out


def detect_products(text: str) -> dict[str, int]:
    """Return {product_id: mention_count} for products found in `text`.

    Word-boundary aware; case-insensitive. A product is counted once
    per distinct alias hit per occurrence.
    """
    if not text:
        return {}
    text_low = text.lower()
    counts: dict[str, int] = {}
    for pid, terms in known_products():
        product_count = 0
        for t in terms:
            if not t:
                continue
            pat = re.compile(rf"\b{re.escape(t.lower())}\b")
            product_count += len(pat.findall(text_low))
        if product_count > 0:
            counts[pid] = product_count
    return counts


__all__ = ["known_products", "detect_products"]
