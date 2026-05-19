"""Stage 7: evidence extraction into structured EvidenceClaims.

Sentence-boundary aware: each chunk is split into sentences first, and
the verb-window matching for each ClaimExtractor cannot cross a
sentence boundary. Every emitted claim records `sentence_index` so the
provenance is explicit.

Each claim's `canonical_capability` is resolved from the alias map
against the matched span at extraction time — this is what makes the
Stage 9 contradiction scan capability-aware. The predicate-vs-capability
distinction comes from `AliasCluster.type` (Wave B): only clusters with
type="capability" can be returned as a claim's canonical_capability.

The claim grammar (`ClaimExtractor` patterns) lives in
`corpus/rules/extractors.yaml`, not in this module. The YAML is loaded
and validated against `ExtractorSpec` (Pydantic, extra="forbid") at
first use and cached via `functools.cache`. A domain consultant can
add or refine an extractor by editing the YAML and opening a PR; no
Python changes are needed.

No free-form reasoning: if the structured pattern doesn't fire, no
claim is emitted.
"""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from cortex_ir.aliases import AliasMap
from cortex_ir.analysis import SupportKind
from cortex_pipeline.ir import (
    EvidenceClaim, NormalizedClaim, RankedEvidence, make_claim_id,
)
from cortex_pipeline.versioning import parse_version_constraints

# Tokens preserve contractions (Wave A fix #1).
_TOKEN_RE = re.compile(r"\w+(?:'\w+)?|[^\w\s]", re.UNICODE)

# Sentence splitter — keeps trailing punctuation attached so chunk
# character offsets stay aligned.
_SENT_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=\S)")


# ─── YAML schema (Wave B) ──────────────────────────────────────────

ExtractorPolarity = Literal["positive", "negative", "interrogative"]


class ExtractorSpec(BaseModel):
    """Pydantic schema for one extractor entry in extractors.yaml.

    extra="forbid" — unknown keys fail validation at load time so typos
    in the YAML surface during CI, not at runtime.
    """
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    language: Literal["en", "pl"]
    polarity: ExtractorPolarity
    support_hint: SupportKind | None = None
    window: int = Field(default=6, ge=1, le=20)
    verb_lemmas: list[str] = Field(min_length=1)
    modifiers: list[str] = Field(default_factory=list)
    target_lemmas: list[str] = Field(default_factory=list)
    negation_markers: list[str] = Field(default_factory=list)


class ExtractorsFile(BaseModel):
    """Top-level schema for corpus/rules/extractors.yaml."""
    model_config = ConfigDict(extra="forbid")
    version: int = Field(default=1, ge=1)
    extractors: list[ExtractorSpec] = Field(min_length=1)


# ─── Runtime dataclass — internal use only ─────────────────────────


@dataclass(frozen=True)
class ClaimExtractor:
    """Internal runtime representation of an ExtractorSpec.

    Frozen + tuples so the hot path doesn't allocate list iterators
    on every claim. Compiled from ExtractorSpec at load time.
    """
    id: str
    language: str
    verb_lemmas: tuple[str, ...]
    modifiers: tuple[str, ...] = ()
    target_lemmas: tuple[str, ...] = ()
    negation_markers: tuple[str, ...] = ()
    window: int = 6
    polarity: str = "positive"
    support_hint: SupportKind | None = None


def _to_runtime(spec: ExtractorSpec) -> ClaimExtractor:
    return ClaimExtractor(
        id=spec.id,
        language=spec.language,
        verb_lemmas=tuple(v.lower() for v in spec.verb_lemmas),
        modifiers=tuple(spec.modifiers),
        target_lemmas=tuple(t.lower() for t in spec.target_lemmas),
        negation_markers=tuple(spec.negation_markers),
        window=spec.window,
        polarity=spec.polarity,
        support_hint=spec.support_hint,
    )


# ─── Loader ────────────────────────────────────────────────────────


def load_extractors(path: Path) -> dict[str, list[ClaimExtractor]]:
    """Load and validate extractors from YAML.

    Returns a dict keyed by language (`en`, `pl`) -> list of compiled
    ClaimExtractor runtime instances. Validation is strict (Pydantic
    extra="forbid"); unknown fields, missing required fields, invalid
    polarities, etc. all raise ValidationError before any extractor is
    returned.
    """
    if not path.exists():
        raise FileNotFoundError(f"extractors file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"extractors file is not a mapping: {path}")
    spec_file = ExtractorsFile.model_validate(raw)
    out: dict[str, list[ClaimExtractor]] = {}
    for spec in spec_file.extractors:
        out.setdefault(spec.language, []).append(_to_runtime(spec))
    return out


# Resolve default path relative to this file: repo-root/corpus/rules/.
# packages/pipeline/src/cortex_pipeline/stages/extract_evidence.py
#   parents[0]=stages, [1]=cortex_pipeline, [2]=src, [3]=pipeline,
#   [4]=packages, [5]=cortex-presales (repo root)
_DEFAULT_EXTRACTORS_PATH = (
    Path(__file__).resolve().parents[5] / "corpus" / "rules" / "extractors.yaml"
)


@functools.cache
def _default_extractors() -> dict[str, list[ClaimExtractor]]:
    """Module-level cached load. First call reads + validates the YAML;
    subsequent calls return the cached compiled extractors. No I/O at
    extraction time."""
    return load_extractors(_DEFAULT_EXTRACTORS_PATH)


# ─── Capability resolution (Wave B: cluster.type aware) ────────────


def _resolve_capability(matched_text: str, aliases: AliasMap) -> str | None:
    """Match the longest *capability* alias-cluster term in matched_text.

    Wave B: the predicate-vs-capability distinction comes from
    `AliasCluster.type` in the YAML, not a hardcoded skip set in
    Python. Clusters with type="predicate" are matched elsewhere but
    cannot be a claim's canonical_capability.
    """
    if not matched_text:
        return None
    text_low = matched_text.lower()
    best: tuple[str, int] | None = None  # (canonical, term_len)
    for cluster in aliases.clusters:
        if cluster.type != "capability":
            continue
        terms: list[str] = (
            [cluster.canonical] + list(cluster.en)
            + list(cluster.pl) + list(cluster.vendor_marketing)
        )
        for term in terms:
            if not term or len(term) < 2:
                continue
            tlow = term.lower()
            if tlow in text_low:
                if best is None or len(tlow) > best[1]:
                    best = (cluster.canonical, len(tlow))
    return best[0] if best else None


# ─── Main extraction (unchanged signature) ─────────────────────────


def extract_evidence(
    ranked: RankedEvidence,
    normalized: NormalizedClaim,
    aliases: AliasMap,
) -> list[EvidenceClaim]:
    by_lang = _default_extractors()
    language = normalized.extracted.parsed.language
    extractors = by_lang.get(language, by_lang.get("en", []))

    out: list[EvidenceClaim] = []
    for rc in ranked.ranked:
        chunk = ranked.chunks.get(rc.chunk_id)
        if chunk is None:
            continue
        sentences = _split_into_sentences(chunk.text)
        for sent_idx, (sent_start, _sent_end, sent_text) in enumerate(sentences):
            tokens = list(_TOKEN_RE.finditer(sent_text))
            for ex in extractors:
                for span_rel in _apply_extractor(ex, tokens):
                    abs_start = sent_start + span_rel[0]
                    abs_end = sent_start + span_rel[1]
                    matched = chunk.text[abs_start:abs_end].strip()
                    if not matched:
                        continue
                    out.append(EvidenceClaim(
                        claim_id=make_claim_id(rc.chunk_id, ex.id, matched),
                        chunk_id=rc.chunk_id,
                        rule_id=ex.id,
                        matched_text=matched,
                        matched_char_start=abs_start,
                        matched_char_end=abs_end,
                        sentence_index=sent_idx,
                        polarity=ex.polarity,  # type: ignore[arg-type]
                        support_hint=ex.support_hint,
                        product_mentioned=chunk.product_id,
                        canonical_capability=_resolve_capability(matched, aliases),
                        version_mentions=parse_version_constraints(matched),
                        platform_mentions=[],
                        rerank_score=rc.rerank_score,
                    ))
    return out


# ─── Internals ─────────────────────────────────────────────────────


def _split_into_sentences(text: str) -> list[tuple[int, int, str]]:
    """Return (char_start, char_end, sentence_text) per sentence."""
    if not text or not text.strip():
        return []
    pieces: list[tuple[int, int, str]] = []
    cursor = 0
    for m in _SENT_BOUNDARY_RE.finditer(text):
        end = m.start()
        sent = text[cursor:end]
        if sent.strip():
            pieces.append((cursor, end, sent))
        cursor = m.end()
    if cursor < len(text):
        sent = text[cursor:len(text)]
        if sent.strip():
            pieces.append((cursor, len(text), sent))
    return pieces


def _apply_extractor(
    ex: ClaimExtractor, tokens: list[re.Match],
) -> list[tuple[int, int]]:
    """Verb + (modifier|target|negation) co-occurrence inside one
    sentence. Returns sentence-relative (start, end) spans."""
    spans: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for i, tok in enumerate(tokens):
        if tok.group(0).lower() not in ex.verb_lemmas:
            continue
        lo = max(0, i - ex.window)
        hi = min(len(tokens), i + ex.window + 1)
        window_tokens = [t.group(0).lower() for t in tokens[lo:hi]]
        window_text = " ".join(window_tokens)
        ok = False
        if ex.modifiers and any(_phrase_in(m, window_text) for m in ex.modifiers):
            ok = True
        if ex.target_lemmas and any(t in window_tokens for t in ex.target_lemmas):
            ok = True
        if ex.negation_markers and any(
            _phrase_in(n, window_text) for n in ex.negation_markers
        ):
            ok = True
        if not (ex.modifiers or ex.target_lemmas or ex.negation_markers):
            ok = True
        if not ok:
            continue
        span = (tokens[lo].start(), tokens[hi - 1].end())
        if span in seen:
            continue
        seen.add(span)
        spans.append(span)
    return spans


def _phrase_in(phrase: str, window_text: str) -> bool:
    p = phrase.lower().strip()
    if " " in p:
        return p in window_text
    return p in window_text.split()
