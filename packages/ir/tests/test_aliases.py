import pytest
from pydantic import ValidationError

from cortex_ir.aliases import AliasMap

_VALID = {
    "version": 1,
    "clusters": [
        {"canonical": "ueba",
         "type": "capability",
         "en": ["UEBA", "user and entity behaviour analytics"],
         "pl": ["UEBA", "analityka behawioralna"]},
        {"canonical": "soar_playbook",
         "type": "capability",
         "en": ["playbook"], "pl": ["playbook", "scenariusz"]},
        {"canonical": "native_support",
         "type": "predicate",
         "en": ["natively"], "pl": ["natywnie"]},
    ],
}


def test_loads_and_resolves_case_insensitive():
    a = AliasMap.model_validate(_VALID)
    assert a.resolve("UEBA") == "ueba"
    assert a.resolve("Analityka Behawioralna", locale="pl") == "ueba"
    assert a.resolve("nothing") is None


def test_locale_scope_respected():
    a = AliasMap.model_validate(_VALID)
    assert a.resolve("analityka behawioralna", locale="en") is None


def test_duplicate_canonical_rejected():
    bad = {**_VALID, "clusters": _VALID["clusters"] +
           [{"canonical": "ueba", "type": "capability", "en": ["dup"]}]}
    with pytest.raises(ValidationError):
        AliasMap.model_validate(bad)


def test_canonicals_listing():
    assert set(AliasMap.model_validate(_VALID).canonicals()) == {
        "ueba", "soar_playbook", "native_support",
    }


# ─── Wave B: AliasCluster.type ────────────────────────────────────


def test_all_clusters_carry_a_typed_field():
    """Positive: every cluster parses with its type field intact."""
    a = AliasMap.model_validate(_VALID)
    assert all(c.type in ("capability", "predicate") for c in a.clusters)
    types = {c.canonical: c.type for c in a.clusters}
    assert types["ueba"] == "capability"
    assert types["soar_playbook"] == "capability"
    assert types["native_support"] == "predicate"


def test_repo_aliases_yaml_parses_with_type_field():
    """The shipped corpus/aliases.yaml must parse under the typed schema."""
    from pathlib import Path

    from cortex_corpus.aliases import load_aliases
    repo_root = Path(__file__).resolve().parents[3]
    a = load_aliases(repo_root / "corpus" / "aliases.yaml")
    predicate_clusters = {c.canonical for c in a.clusters if c.type == "predicate"}
    assert predicate_clusters == {
        "bundle", "native_support", "integration_required",
    }
    capability_clusters = {c.canonical for c in a.clusters if c.type == "capability"}
    expected_capabilities = {
        "ueba", "edr", "ngav", "soar_playbook",
        "xdr_endpoint_agent", "broker_vm",
    }
    assert expected_capabilities.issubset(capability_clusters)


def test_missing_type_field_rejected():
    """Negative: a cluster without `type` fails validation."""
    bad = {
        "version": 1,
        "clusters": [{"canonical": "untyped", "en": ["foo"]}],
    }
    with pytest.raises(ValidationError) as exc:
        AliasMap.model_validate(bad)
    assert "type" in str(exc.value).lower()


def test_invalid_type_value_rejected():
    """Negative: a cluster with type='something_else' fails validation."""
    bad = {
        "version": 1,
        "clusters": [
            {"canonical": "weird", "type": "something_else", "en": ["foo"]},
        ],
    }
    with pytest.raises(ValidationError):
        AliasMap.model_validate(bad)


def test_unknown_field_on_cluster_rejected():
    """Negative: extra='forbid' rejects unknown keys."""
    bad = {
        "version": 1,
        "clusters": [
            {"canonical": "ueba", "type": "capability",
             "en": ["UEBA"], "unknown_field": "boom"},
        ],
    }
    with pytest.raises(ValidationError):
        AliasMap.model_validate(bad)
