import pytest

from cortex_ir.types import new_run_id
from cortex_pipeline.stages.parse import parse_requirement


def test_simple_sentence_tokenizes_and_detects_interrogative_form():
    p = parse_requirement(new_run_id(), "Does XSIAM provide UEBA?", "en")
    assert [t.text for t in p.tokens][:3] == ["Does", "XSIAM", "provide"]
    assert p.has_negation is False


def test_negation_detected():
    p = parse_requirement(new_run_id(),
                          "XSIAM does not support z/OS deployments.", "en")
    assert p.has_negation is True


def test_modal_verbs_collected():
    p = parse_requirement(new_run_id(),
                          "The agent must run on Windows 10.", "en")
    assert "must" in p.modal_verbs


def test_polish_tokenization():
    p = parse_requirement(new_run_id(), "Czy XSIAM zapewnia UEBA?", "pl")
    assert p.tokens[0].normalized == "czy"


def test_empty_input_produces_no_tokens():
    p = parse_requirement(new_run_id(), "", "en")
    assert p.tokens == []


# ─── Wave A #1: contraction preservation ───────────────────────────

@pytest.mark.parametrize("contraction,text", [
    ("doesn't", "XSIAM doesn't support z/OS."),
    ("isn't",   "z/OS isn't a supported platform."),
    ("aren't",  "Mainframes aren't supported."),
    ("won't",   "The agent won't deploy on z/OS."),
])
def test_contraction_is_a_single_token(contraction, text):
    p = parse_requirement(new_run_id(), text, "en")
    normalized = [t.normalized for t in p.tokens]
    assert contraction in normalized, (
        f"{contraction!r} should be one token, got {normalized}"
    )


@pytest.mark.parametrize("text", [
    "XSIAM doesn't support z/OS.",
    "z/OS isn't a supported platform.",
    "XDR aren't deployed there.",
    "The agent won't run.",
])
def test_contraction_triggers_negation_flag(text):
    p = parse_requirement(new_run_id(), text, "en")
    assert p.has_negation is True, (
        f"contraction in {text!r} should mark has_negation=True"
    )


def test_contraction_does_not_break_modal_detection():
    p = parse_requirement(
        new_run_id(), "The agent must deploy, but it doesn't on z/OS.", "en",
    )
    assert "must" in p.modal_verbs
    assert "doesn't" in [t.normalized for t in p.tokens]
