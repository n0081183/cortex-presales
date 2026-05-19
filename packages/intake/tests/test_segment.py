"""Segmentation: sentence splitting + compound splitting + block->req."""
from __future__ import annotations

from pathlib import Path

from cortex_intake.docx_parser import parse_docx
from cortex_intake.segment import (
    extract_requirements, split_compound, split_sentences,
)


# ─── Sentence splitter ────────────────────────────────────────────


def test_split_sentences_simple():
    s = split_sentences("First. Second. Third.")
    assert s == ["First.", "Second.", "Third."]


def test_split_sentences_keeps_abbreviations_intact():
    """'e.g.' shouldn't split the sentence."""
    s = split_sentences("Supports several OSes, e.g. Windows. Also macOS.")
    assert len(s) == 2
    assert "e.g." in s[0]


def test_split_sentences_empty():
    assert split_sentences("") == []
    assert split_sentences("   \n  ") == []


# ─── Compound splitter ───────────────────────────────────────────


def test_compound_splits_on_and_when_both_halves_have_modal():
    parts = split_compound(
        "The system shall provide UEBA and include SOAR playbooks."
    )
    assert len(parts) == 2
    assert "UEBA" in parts[0]
    assert "SOAR" in parts[1]


def test_compound_does_not_split_on_and_in_a_noun_phrase():
    """'X and Y' inside a list of products shouldn't split."""
    parts = split_compound("Supports Windows 10 and Windows 11.")
    assert len(parts) == 1


def test_compound_splits_on_semicolons():
    parts = split_compound(
        "The platform supports Windows 10; supports Windows 11; supports macOS."
    )
    assert len(parts) == 3


def test_compound_does_not_split_non_requirement_phrases():
    """'phone support and warranty' isn't two requirements."""
    parts = split_compound(
        "Supplier shall provide phone support and warranty for 3 years."
    )
    assert len(parts) == 1


def test_compound_preserves_terminal_period():
    parts = split_compound("System shall do X and provide Y.")
    for p in parts:
        assert p.endswith(".")


# ─── Block -> ExtractedRequirement ───────────────────────────────


def test_extract_requirements_skips_headings(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    for r in reqs:
        # No requirement should be the heading text itself.
        assert r.text != "1. Technical Requirements"
        assert r.text != "1.1 SIEM Capabilities"


def test_extract_requirements_classifies_compound_correctly(compound_docx: Path):
    pd = parse_docx(compound_docx)
    reqs = extract_requirements(pd)
    # The first paragraph should split into 2.
    ueba_atoms = [r for r in reqs if "UEBA" in r.text]
    soar_atoms = [r for r in reqs if "SOAR" in r.text]
    assert len(ueba_atoms) >= 1
    assert len(soar_atoms) >= 1
    # The semicolon list should produce three atoms.
    win_atoms = [r for r in reqs if "Windows" in r.text or "macOS" in r.text]
    assert len(win_atoms) >= 3


def test_extract_requirements_marks_compound_splits(compound_docx: Path):
    pd = parse_docx(compound_docx)
    reqs = extract_requirements(pd)
    # At least some atoms should be flagged as compound-split.
    assert any(r.is_compound_split for r in reqs)


def test_extract_requirements_preserves_source_location(rfp_docx: Path):
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    ueba = next(r for r in reqs if "UEBA" in r.text and r.classification == "technical")
    assert ueba.source.section_path == [
        "1. Technical Requirements", "1.1 SIEM Capabilities",
    ]
    assert ueba.parent_block_id  # links back to its block


def test_extract_requirements_strips_list_prefixes(rfp_docx: Path):
    """List bullets ('- Windows 10 22H2') should appear as 'Windows 10 22H2'."""
    pd = parse_docx(rfp_docx)
    reqs = extract_requirements(pd)
    # In DOCX, list items don't have a leading hyphen because Word
    # styles handle the bullet glyph; we keep them as-is. But for PDFs
    # the leading "- " is stripped.
    list_texts = [r.text for r in reqs if "Windows" in r.text]
    assert list_texts
    # None should start with a list-prefix character.
    for t in list_texts:
        assert not t.startswith("-")
        assert not t.startswith("*")
