"""Wave A #4: scope-mismatch detection."""

from cortex_ir.types import new_run_id
from cortex_pipeline.stages.extract import extract_constraints
from cortex_pipeline.stages.normalize import normalize_claim
from cortex_pipeline.stages.parse import parse_requirement
from cortex_pipeline.stages.query import detect_scope_mismatch


def _normalize(text: str, ontology, aliases):
    parsed = parse_requirement(new_run_id(), text, "en")
    extracted = extract_constraints(parsed, ontology, aliases)
    return normalize_claim(extracted, aliases, ontology)


def test_mismatch_when_requirement_mentions_product_not_in_scope(
    ontology, aliases,
):
    n = _normalize("Does Cortex XDR support endpoint isolation?",
                   ontology, aliases)
    mismatched, mentioned = detect_scope_mismatch(n, ["xsiam"])
    assert mismatched is True
    assert "xdr" in mentioned


def test_no_mismatch_when_requirement_mentions_nothing(ontology, aliases):
    n = _normalize("Does it support endpoint isolation?", ontology, aliases)
    mismatched, mentioned = detect_scope_mismatch(n, ["xsiam"])
    assert mismatched is False
    assert mentioned == []


def test_no_mismatch_when_intersection_nonempty(ontology, aliases):
    n = _normalize("Does XSIAM support UEBA?", ontology, aliases)
    mismatched, _ = detect_scope_mismatch(n, ["xsiam", "xdr"])
    assert mismatched is False


def test_mismatch_when_multi_product_requirement_doesnt_overlap_scope(
    ontology, aliases,
):
    n = _normalize("Does XDR or XSOAR support webhook callbacks?",
                   ontology, aliases)
    mismatched, mentioned = detect_scope_mismatch(n, ["xsiam"])
    assert mismatched is True
    assert "xdr" in mentioned or "xsoar" in mentioned
