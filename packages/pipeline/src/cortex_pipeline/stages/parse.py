"""Stage 1: requirement parsing.

Deterministic. Tokenizes on Unicode word boundaries; flags modal verbs
and negation markers per language. No POS/DEP; downstream stages use
structured matchers rather than syntactic parses.
"""
from __future__ import annotations

import re

from cortex_ir.types import Locale, RunId
from cortex_pipeline.ir import ParsedRequirement, TokenInfo

_TOKEN_RE = re.compile(r"\w+(?:\'\w+)?|[^\w\s]", re.UNICODE)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=\S)")

_MODALS = {
    "en": {"must", "should", "shall", "may", "might", "could", "would", "ought"},
    "pl": {"musi", "musimy", "powinien", "powinna", "powinno",
           "może", "trzeba"},
}
_NEG = {
    "en": {"not", "n't", "no", "never", "without", "neither", "nor",
           "cannot", "doesn't", "isn't", "aren't", "won't", "wasn't",
           "weren't", "didn't", "hasn't", "haven't", "hadn't"},
    "pl": {"nie", "bez", "żaden", "żadna", "żadne"},
}


def parse_requirement(
    run_id: RunId, text: str, language: Locale,
) -> ParsedRequirement:
    text = text.strip()
    tokens: list[TokenInfo] = []
    for i, m in enumerate(_TOKEN_RE.finditer(text)):
        tok = m.group(0)
        tokens.append(TokenInfo(
            text=tok,
            normalized=tok.lower(),
            position=i,
            char_start=m.start(),
            char_end=m.end(),
            is_alpha=tok.isalpha(),
            is_digit=tok.isdigit(),
            is_punct=not (tok.isalnum() or tok.isspace()),
        ))

    sentences = [s.strip() for s in _SENTENCE_RE.split(text) if s and s.strip()]
    if not sentences:
        sentences = [text] if text else []

    modal_set = _MODALS.get(language, _MODALS["en"])
    neg_set = _NEG.get(language, _NEG["en"])

    modal_verbs = sorted({t.normalized for t in tokens if t.normalized in modal_set})
    has_neg = any(t.normalized in neg_set for t in tokens)

    return ParsedRequirement(
        run_id=run_id, raw_text=text, language=language,
        sentences=sentences, tokens=tokens,
        has_negation=has_neg, modal_verbs=modal_verbs,
    )
