from cortex_ir.types import new_run_id
from cortex_pipeline.stages.extract import extract_constraints
from cortex_pipeline.stages.parse import parse_requirement


def test_product_mention_and_capability(ontology, aliases):
    p = parse_requirement(new_run_id(), "Does Cortex XSIAM provide UEBA?", "en")
    e = extract_constraints(p, ontology, aliases)
    assert any(pm.product_id == "xsiam" for pm in e.products)
    assert any(cm.canonical == "ueba" for cm in e.capabilities)
    assert e.polarity == "interrogative"


def test_unresolved_terms_flagged(ontology, aliases):
    p = parse_requirement(
        new_run_id(),
        "Does XSIAM include the FooBar Quantum Engine?", "en",
    )
    e = extract_constraints(p, ontology, aliases)
    # FooBar is capitalized and not in the alias map or ontology.
    assert any("FooBar" in t for t in e.unresolved_terms) or \
           any("Quantum" in t for t in e.unresolved_terms)


def test_broker_vm_alias_resolves(ontology, aliases):
    p = parse_requirement(
        new_run_id(),
        "The intermediary component must be deployed in DMZ.", "en",
    )
    e = extract_constraints(p, ontology, aliases)
    assert any(cm.canonical == "broker_vm" for cm in e.capabilities)


def test_negative_polarity_with_negation(ontology, aliases):
    p = parse_requirement(
        new_run_id(),
        "XSIAM does not support deployments on legacy mainframes.", "en",
    )
    e = extract_constraints(p, ontology, aliases)
    # Starts with "XSIAM" (not interrogative starter) -> negative due to "not"
    assert e.polarity == "negative"
