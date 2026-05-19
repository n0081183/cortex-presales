"""Wave B: extractors.yaml schema validation and round-trip tests.

The runtime behaviour of Stage 7 is exercised by test_evidence_extraction;
this file specifically validates that:
  - the shipped extractors.yaml parses under the strict Pydantic schema,
  - typos / unknown fields / invalid polarities are rejected at load
    time (not at extraction time, when they'd be much harder to debug),
  - the YAML→ExtractorSpec→ClaimExtractor round-trip preserves the
    full set of rule_ids that the prior in-code tuples had.
"""
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from cortex_pipeline.stages.extract_evidence import (
    ClaimExtractor, ExtractorSpec, ExtractorsFile,
    _DEFAULT_EXTRACTORS_PATH, load_extractors,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
EXTRACTORS_PATH = REPO_ROOT / "corpus" / "rules" / "extractors.yaml"


# ─── Positive: schema validates ────────────────────────────────────


def test_extractor_yaml_schema_validates():
    """The shipped extractors.yaml passes Pydantic validation."""
    raw = yaml.safe_load(EXTRACTORS_PATH.read_text(encoding="utf-8"))
    spec_file = ExtractorsFile.model_validate(raw)
    assert spec_file.version >= 1
    assert len(spec_file.extractors) >= 1
    ids = [e.id for e in spec_file.extractors]
    # No duplicates allowed (would be a content bug, not a schema bug,
    # but the YAML in repo must not have them).
    assert len(set(ids)) == len(ids), f"duplicate extractor ids in YAML: {ids}"


def test_load_extractors_returns_per_language_lists():
    by_lang = load_extractors(EXTRACTORS_PATH)
    assert set(by_lang.keys()) == {"en", "pl"}
    assert all(isinstance(e, ClaimExtractor) for lst in by_lang.values() for e in lst)


# ─── Negative: unknown field rejected ──────────────────────────────


def test_extractor_yaml_with_unknown_field_rejected(tmp_path: Path):
    """extra='forbid' must reject typos like `verbs:` (real field is
    `verb_lemmas`). Catching this at load time prevents a silently
    inactive extractor in production."""
    bad = {
        "version": 1,
        "extractors": [
            {
                "id": "broken_extractor",
                "language": "en",
                "polarity": "positive",
                "window": 5,
                "verb_lemmas": ["support"],
                "verbs": ["support"],  # typo / unknown field
            },
        ],
    }
    bad_path = tmp_path / "bad_extractors.yaml"
    bad_path.write_text(yaml.safe_dump(bad), encoding="utf-8")
    with pytest.raises(ValidationError) as exc:
        load_extractors(bad_path)
    msg = str(exc.value).lower()
    assert "extra" in msg or "forbidden" in msg or "verbs" in msg


# ─── Negative: invalid polarity rejected ───────────────────────────


def test_extractor_yaml_with_invalid_polarity_rejected(tmp_path: Path):
    """An undefined polarity (e.g. 'maybe') must be rejected at load
    time. Polarity drives downstream voting, so loose values are a
    pipeline-correctness risk."""
    bad = {
        "version": 1,
        "extractors": [
            {
                "id": "maybe_extractor",
                "language": "en",
                "polarity": "maybe",  # not in Literal
                "window": 5,
                "verb_lemmas": ["support"],
            },
        ],
    }
    bad_path = tmp_path / "bad_extractors.yaml"
    bad_path.write_text(yaml.safe_dump(bad), encoding="utf-8")
    with pytest.raises(ValidationError) as exc:
        load_extractors(bad_path)
    assert "polarity" in str(exc.value).lower()


def test_extractor_yaml_with_missing_required_field_rejected(tmp_path: Path):
    """An extractor without verb_lemmas (the only thing it must have)
    fails validation — there is nothing to anchor the pattern on."""
    bad = {
        "version": 1,
        "extractors": [
            {
                "id": "no_verbs",
                "language": "en",
                "polarity": "positive",
                "window": 5,
                # verb_lemmas missing
            },
        ],
    }
    bad_path = tmp_path / "bad_extractors.yaml"
    bad_path.write_text(yaml.safe_dump(bad), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_extractors(bad_path)


def test_extractor_yaml_with_invalid_id_rejected(tmp_path: Path):
    """IDs must match `^[a-z][a-z0-9_]{0,63}$` — no spaces, no upper case."""
    bad = {
        "version": 1,
        "extractors": [
            {
                "id": "Has Spaces",
                "language": "en",
                "polarity": "positive",
                "window": 5,
                "verb_lemmas": ["support"],
            },
        ],
    }
    bad_path = tmp_path / "bad_extractors.yaml"
    bad_path.write_text(yaml.safe_dump(bad), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_extractors(bad_path)


# ─── Round-trip: YAML matches what the Python tuples used to define ─

_PRIOR_RULE_IDS = {
    # The five EN extractors from the prior in-code _EXTRACTORS_EN tuple.
    "native_support_en",
    "integration_required_en",
    "bundle_available_en",
    "partial_support_en",
    "explicit_negation_en",
    # The three PL extractors from the prior in-code _EXTRACTORS_PL tuple.
    "native_support_pl",
    "integration_required_pl",
    "explicit_negation_pl",
}


def test_extractor_yaml_round_trip():
    """The set of rule_ids loaded from YAML must exactly match the
    set of rule_ids previously defined in the Python tuples. This is
    the contract that proves the data-vs-code swap was lossless."""
    by_lang = load_extractors(EXTRACTORS_PATH)
    all_ids = {e.id for lst in by_lang.values() for e in lst}
    assert all_ids == _PRIOR_RULE_IDS, (
        f"YAML round-trip differs from prior in-code tuples:\n"
        f"  only in YAML:   {all_ids - _PRIOR_RULE_IDS}\n"
        f"  only in tuples: {_PRIOR_RULE_IDS - all_ids}"
    )


def test_extractor_compiled_runtime_matches_spec():
    """Every spec compiles to a frozen ClaimExtractor with tupled
    fields — confirms _to_runtime() didn't drop or rename anything."""
    by_lang = load_extractors(EXTRACTORS_PATH)
    for lang, extractors in by_lang.items():
        for ex in extractors:
            assert isinstance(ex.verb_lemmas, tuple)
            assert isinstance(ex.modifiers, tuple)
            assert isinstance(ex.target_lemmas, tuple)
            assert isinstance(ex.negation_markers, tuple)
            assert ex.language == lang
            assert ex.window >= 1
            # Verbs always lower-cased by the loader.
            assert all(v == v.lower() for v in ex.verb_lemmas)


def test_default_extractors_cache_returns_same_object_twice():
    """Module-level cache must not re-load YAML on every call."""
    from cortex_pipeline.stages.extract_evidence import _default_extractors
    a = _default_extractors()
    b = _default_extractors()
    assert a is b


def test_default_path_points_to_shipped_file():
    """The default extractors path must resolve to the shipped YAML."""
    assert _DEFAULT_EXTRACTORS_PATH.exists()
    assert _DEFAULT_EXTRACTORS_PATH.name == "extractors.yaml"
