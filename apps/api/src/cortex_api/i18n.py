"""PL/EN message bundles."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class I18nRegistry:
    bundles: dict[str, dict[str, str]]

    @classmethod
    def load(cls, locales_dir: Path) -> "I18nRegistry":
        bundles: dict[str, dict[str, str]] = {}
        for f in sorted(locales_dir.glob("*.yaml")):
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            if not isinstance(data, dict):
                raise ValueError(f"locale file {f} is not a mapping")
            bundles[f.stem] = _flatten(data)
        return cls(bundles=bundles)

    def t(self, locale: str, key: str, **params: Any) -> str:
        msg = self.bundles.get(locale, {}).get(key)
        if msg is None:
            msg = self.bundles.get("en", {}).get(key, key)
        return msg.format(**params) if params else msg


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in data.items():
        key = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            out.update(_flatten(v, key))
        elif isinstance(v, str):
            out[key] = v
        else:
            raise TypeError(f"unsupported value at {key}: {type(v).__name__}")
    return out
