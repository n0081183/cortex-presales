"""Server-side i18n.

The UI's own labels are handled in the frontend i18n bundle. This
module is for messages that originate on the server: validation
errors, intake parse warnings, batch failure summaries. The server
needs to know the user's language to localize those.

We translate at the OUTBOUND boundary only — the underlying packages
keep their canonical English error strings; we map known keys to
localized text here before sending the response.
"""
from __future__ import annotations

from typing import Literal


Language = Literal["en", "pl"]


_TABLE: dict[str, dict[str, str]] = {
    "intake.upload_too_large": {
        "en": "Uploaded file is too large (limit: {limit_mb} MB).",
        "pl": "Przesłany plik jest za duży (limit: {limit_mb} MB).",
    },
    "intake.unsupported_format": {
        "en": "Unsupported file format: {ext}. Only PDF and DOCX accepted.",
        "pl": "Nieobsługiwany format pliku: {ext}. Dozwolone tylko PDF i DOCX.",
    },
    "intake.parse_failed": {
        "en": "Failed to parse document: {reason}.",
        "pl": "Nie udało się przetworzyć dokumentu: {reason}.",
    },
    "intake.no_requirements_found": {
        "en": "The document was parsed but no requirements were extracted.",
        "pl": "Dokument został przetworzony, ale nie znaleziono żadnych wymagań.",
    },
    "verify.no_active_bundle": {
        "en": "No active bundle is loaded. Run `cortex sync run` and "
              "`cortex sync switch` before verifying.",
        "pl": "Brak aktywnego pakietu indeksu. Uruchom `cortex sync run` "
              "i `cortex sync switch` przed weryfikacją.",
    },
    "verify.unknown_product": {
        "en": "Unknown product: {product_id}. See /api/products.",
        "pl": "Nieznany produkt: {product_id}. Zobacz /api/products.",
    },
    "batch.not_found": {
        "en": "Batch not found: {batch_id}.",
        "pl": "Nie znaleziono pakietu wymagań: {batch_id}.",
    },
    "batch.run_failed": {
        "en": "Batch run failed: {reason}.",
        "pl": "Uruchomienie pakietu zakończyło się błędem: {reason}.",
    },
    "recommend.no_active_bundle": {
        "en": "Recommend mode needs an active bundle. None is loaded.",
        "pl": "Tryb rekomendacji wymaga aktywnego pakietu. Brak aktywnego.",
    },
}


def t(key: str, language: Language, **kwargs) -> str:
    """Localized string. Falls back to English then to the key itself."""
    entry = _TABLE.get(key)
    if entry is None:
        return key
    template = entry.get(language) or entry.get("en") or key
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError):
        return template
