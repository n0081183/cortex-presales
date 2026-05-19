"""Wave A #3: contradiction scan groups by (product, capability)."""

from cortex_pipeline.ir import EvidenceClaim, make_claim_id
from cortex_pipeline.stages.contradiction import scan_contradictions

_CHUNK_A = "a" * 64
_CHUNK_B = "b" * 64


def _claim(*, rule_id: str, polarity: str, support_hint: str,
           product: str, capability: str | None, chunk: str,
           text: str) -> EvidenceClaim:
    return EvidenceClaim(
        claim_id=make_claim_id(chunk, rule_id, text),
        chunk_id=chunk, rule_id=rule_id,
        matched_text=text,
        matched_char_start=0, matched_char_end=len(text),
        sentence_index=0,
        polarity=polarity, support_hint=support_hint,
        product_mentioned=product,
        canonical_capability=capability,
        version_mentions=[], platform_mentions=[],
        rerank_score=0.6,
    )


def test_native_and_unsupported_different_capabilities_is_not_a_contradiction():
    """native(UEBA) + unsupported(z/OS) for same product: NO contradiction."""
    claims = [
        _claim(rule_id="native_support_en", polarity="positive",
               support_hint="native", product="xsiam",
               capability="ueba", chunk=_CHUNK_A,
               text="natively supports UEBA"),
        _claim(rule_id="explicit_negation_en", polarity="negative",
               support_hint="unsupported", product="xsiam",
               capability=None,  # z/OS not in alias map -> None
               chunk=_CHUNK_B,
               text="does not support z/OS"),
    ]
    out = scan_contradictions(claims)
    assert out == []


def test_native_and_unsupported_same_capability_is_a_contradiction():
    """native(UEBA) + unsupported(UEBA) for same product: IS a contradiction."""
    claims = [
        _claim(rule_id="native_support_en", polarity="positive",
               support_hint="native", product="xsiam",
               capability="ueba", chunk=_CHUNK_A,
               text="natively supports UEBA"),
        _claim(rule_id="explicit_negation_en", polarity="negative",
               support_hint="unsupported", product="xsiam",
               capability="ueba", chunk=_CHUNK_B,
               text="does not support UEBA"),
    ]
    out = scan_contradictions(claims)
    assert len(out) == 1
    assert out[0].product_id == "xsiam"
    assert {out[0].a_says, out[0].b_says} == {"native", "unsupported"}


def test_native_and_partial_same_capability_is_not_a_contradiction():
    """{native, partial} was dropped from _INCOMPATIBLE in Wave A."""
    claims = [
        _claim(rule_id="native_support_en", polarity="positive",
               support_hint="native", product="xsiam",
               capability="ueba", chunk=_CHUNK_A,
               text="natively supports UEBA"),
        _claim(rule_id="partial_support_en", polarity="positive",
               support_hint="partial", product="xsiam",
               capability="ueba", chunk=_CHUNK_B,
               text="partially supports legacy UEBA"),
    ]
    assert scan_contradictions(claims) == []


def test_claims_without_capability_are_excluded_from_scan():
    """Claims with no resolved canonical_capability can't be scanned."""
    claims = [
        _claim(rule_id="native_support_en", polarity="positive",
               support_hint="native", product="xsiam",
               capability=None, chunk=_CHUNK_A,
               text="natively supports something"),
        _claim(rule_id="explicit_negation_en", polarity="negative",
               support_hint="unsupported", product="xsiam",
               capability=None, chunk=_CHUNK_B,
               text="does not support something"),
    ]
    assert scan_contradictions(claims) == []
