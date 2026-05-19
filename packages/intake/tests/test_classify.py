"""Classifier tests."""
from __future__ import annotations

import pytest

from cortex_intake.classify import classify_requirement


@pytest.mark.parametrize("text", [
    "The system shall provide UEBA natively.",
    "Cortex XSIAM must include SOAR playbooks in the standard bundle.",
    "XSIAM requires integration with XSOAR to run advanced playbooks.",
    "The endpoint agent supports EDR on Windows 10.",
])
def test_classify_technical(text: str):
    kind, conf, reasons = classify_requirement(text)
    assert kind == "technical", f"{text!r} -> {kind} ({reasons})"
    assert conf >= 0.5
    assert reasons  # reasons populated


@pytest.mark.parametrize("text", [
    "Supplier shall provide 24/7 phone support and warranty for 3 years.",
    "Invoicing shall be monthly in arrears.",
    "Vendor will provide on-site training in the first quarter.",
])
def test_classify_non_technical(text: str):
    kind, _conf, reasons = classify_requirement(text)
    assert kind == "non_technical", f"{text!r} -> {kind} ({reasons})"


@pytest.mark.parametrize("text", [
    "Page 1 of 5",
    "© 2024 Acme Corp",
    "3.1",
])
def test_classify_metadata(text: str):
    kind, _conf, _reasons = classify_requirement(text)
    assert kind == "metadata"


def test_short_fragments_are_metadata():
    """Tiny strings (TOC entries, page numbers) are metadata."""
    kind, _, _ = classify_requirement("UEBA")
    assert kind == "metadata"


def test_capability_without_modal_still_technical():
    """A capability mention is enough signal to flag technical
    even without a modal verb."""
    kind, _, _ = classify_requirement(
        "UEBA is included in the standard XSIAM bundle."
    )
    assert kind == "technical"


def test_classification_reasons_populated_for_technical():
    _, _, reasons = classify_requirement(
        "Cortex XSIAM shall support UEBA natively."
    )
    # At least one reason references the capability or modal.
    joined = " ".join(reasons).lower()
    assert "ueba" in joined or "capability" in joined
    assert "modal" in joined or "verb" in joined


def test_non_technical_marker_dominates_when_no_capability():
    """A 'shall' phrase about delivery is non-technical."""
    kind, _, _ = classify_requirement(
        "Supplier shall deliver onsite training within 30 days."
    )
    assert kind == "non_technical"


def test_polish_capability_mentions_classified_technical():
    """The alias loader pulls in Polish aliases too, so a Polish
    sentence with a known PL alias is recognised."""
    # "analityka behawioralna" -> ueba in the PL alias map.
    kind, _, reasons = classify_requirement(
        "System powinien zapewniać analityka behawioralna natywnie."
    )
    assert kind == "technical", reasons
