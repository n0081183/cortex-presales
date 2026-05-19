from cortex_ir.types import new_run_id
from cortex_pipeline.stages.extract import extract_constraints
from cortex_pipeline.stages.normalize import normalize_claim
from cortex_pipeline.stages.parse import parse_requirement


def test_canonical_predicate_supports(ontology, aliases):
    p = parse_requirement(new_run_id(), "Does XSIAM provide UEBA?", "en")
    e = extract_constraints(p, ontology, aliases)
    n = normalize_claim(e, aliases, ontology)
    assert n.canonical_predicate == "supports"
    assert "xsiam" in n.canonical_products
    assert "ueba" in n.canonical_capabilities


def test_canonical_predicate_integration(ontology, aliases):
    p = parse_requirement(
        new_run_id(),
        "Cortex XSIAM requires integration with Active Directory.", "en",
    )
    e = extract_constraints(p, ontology, aliases)
    n = normalize_claim(e, aliases, ontology)
    assert n.canonical_predicate == "requires_integration"


def test_canonical_predicate_bundle(ontology, aliases):
    p = parse_requirement(
        new_run_id(),
        "Is SOAR included in the XSIAM bundle?", "en",
    )
    e = extract_constraints(p, ontology, aliases)
    n = normalize_claim(e, aliases, ontology)
    assert n.canonical_predicate == "includes_bundle"
