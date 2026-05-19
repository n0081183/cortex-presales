"""Segmentation: Block -> ExtractedRequirement candidates.

Two operations:

1. **Sentence splitting** — break a paragraph into sentences. Used for
   prose paragraphs; list items and table rows are 1-block-1-candidate.

2. **Compound splitting** — when a single sentence asks for multiple
   things, split it into atomic requirements. Examples:

     "The system shall provide UEBA and include SOAR playbooks."
       -> "The system shall provide UEBA."
       -> "The system shall include SOAR playbooks."

     "Supports Windows 10, Windows 11, and macOS."
       -> "Supports Windows 10."
       -> "Supports Windows 11."
       -> "Supports macOS."

We're conservative: we split only when both halves look like
self-contained requirements (have a subject or modal verb pattern).
Over-splitting is worse than under-splitting — false atoms inflate
the work the user has to review.

Compound-split children inherit the parent's `source` (so traceability
points to the same paragraph) but get distinct `requirement_id`s
(content-addressed by the split text).
"""
from __future__ import annotations

import hashlib
import re
from typing import Iterable

from cortex_intake._ontology import detect_products, known_products
from cortex_intake.classify import classify_requirement
from cortex_intake.ir import (
    Block, BlockKind, ExtractedRequirement, ParsedDocument, RequirementKind,
    SourceLocation,
)

# ─── Sentence splitting ────────────────────────────────────────────


# Conservative sentence splitter: split on `.!?` followed by whitespace
# and a capital letter or digit. Avoids splitting on common
# abbreviations and numeric "1.2.3" patterns.
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
# Don't split when the period is preceded by a common short token that
# could be an abbreviation, OR by a digit (version numbers like "1.2.").
_ABBREVS = {
    "e.g", "i.e", "etc", "vs", "fig", "sec", "ch", "no", "vol",
    "mr", "ms", "dr", "prof", "incl", "approx", "min", "max",
}


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences. Returns trimmed, non-empty strings."""
    text = text.strip()
    if not text:
        return []
    raw = _SENT_SPLIT_RE.split(text)
    # Post-process: merge fragments where a split was a false positive.
    out: list[str] = []
    buf = ""
    for piece in raw:
        candidate = (buf + " " + piece).strip() if buf else piece.strip()
        if _ends_with_abbrev(candidate):
            buf = candidate
            continue
        out.append(candidate)
        buf = ""
    if buf:
        out.append(buf)
    return [s for s in out if s]


def _ends_with_abbrev(s: str) -> bool:
    if not s.endswith("."):
        return False
    last = s.rsplit(maxsplit=1)[-1].lower().rstrip(".")
    return last in _ABBREVS


# ─── Compound splitting ────────────────────────────────────────────


# Modal-verb / "shall|must|will|should|may|can" anchors a requirement.
_MODAL_RE = re.compile(
    r"\b(shall|must|will|should|may|can|supports?|provides?|includes?|"
    r"requires?|enables?)\b",
    re.IGNORECASE,
)

# Connectors we may split on.
_AND_SPLIT_RE = re.compile(r"\s+and\s+")
_SEMICOLON_SPLIT_RE = re.compile(r"\s*;\s+")


def split_compound(sentence: str) -> list[str]:
    """Split a single sentence into atomic requirements if it's
    structurally compound. Returns ≥1 sentences.

    Heuristic:
      - First try semicolons (very clean signal of a list).
      - Then try modal distribution: "X must A and B" where modal+A
        and an implied modal+B are both predicate-shaped.
      - Then try " and " between two halves that BOTH look like
        requirements (each contains a modal or capability verb).
      - Else: return the sentence unchanged.

    Conservative by design: under-splitting produces a longer-than-ideal
    requirement that still verifies correctly; over-splitting produces
    fragments that confuse the verify pipeline.
    """
    s = sentence.strip()
    if not s:
        return []

    # Semicolon split — clear signal of an enumeration when each side
    # has a modal verb or matches a "Foo: bar; baz; quux" list shape.
    if ";" in s:
        parts = [p.strip().rstrip(",") for p in _SEMICOLON_SPLIT_RE.split(s) if p.strip()]
        if len(parts) >= 2 and all(_looks_like_requirement(p) for p in parts):
            return parts

    # Two-half " and " split — requires both halves to be standalone.
    parts = _AND_SPLIT_RE.split(s)
    if len(parts) == 2:
        a, b = parts[0].strip(), parts[1].strip().rstrip(".")
        # Modal-distribution: "<subj> <modal> <pred-a> and <pred-b>"
        # where b starts with a verb-form word (modal or capability
        # verb). This is the only safe form of distribution — a bare
        # noun-phrase second half ("Windows 11", "warranty for 3 years")
        # would produce a nonsense atom if distributed.
        b_starts_with_modal = bool(_MODAL_RE.match(b))
        if (_looks_like_requirement(a) and b_starts_with_modal
                and len(a) > 12 and len(b) > 4):
            distributed = _distribute_modal(a, b)
            if distributed is not None:
                return [_with_period(a), _with_period(distributed)]

        # Both halves are full standalone requirements.
        if (_looks_like_requirement(a) and _looks_like_requirement(b)
                and len(a) > 12 and len(b) > 12):
            return [_with_period(a), _with_period(b)]

    return [s]


def _distribute_modal(predicate_a: str, predicate_b_tail: str) -> str | None:
    """For "<subject> <modal> <pred-a>", build "<subject> <modal> <pred-b>".

    Returns None when the modal anchor can't be cleanly extracted. The
    captured prefix runs from the start of `predicate_a` through and
    including the modal verb.
    """
    m = _MODAL_RE.search(predicate_a)
    if m is None:
        return None
    prefix = predicate_a[:m.end()].strip()  # e.g. "The system must"
    if not prefix or len(prefix) < 3:
        return None
    return f"{prefix} {predicate_b_tail}".strip()


def _with_period(s: str) -> str:
    s = s.rstrip()
    return s if s.endswith((".", "!", "?")) else s + "."


def _looks_like_requirement(s: str) -> bool:
    """Loose check: does this fragment contain a verb that anchors a
    requirement? Used as a guard against over-splitting."""
    return bool(_MODAL_RE.search(s))


# ─── Block -> requirements ────────────────────────────────────────


def extract_requirements_from_block(
    block: Block, document_id: str, language: str = "en",
    *, local_scope: list[str] | None = None,
) -> list[ExtractedRequirement]:
    """Turn one Block into 0 or more ExtractedRequirements.

    Headings produce zero requirements (they're navigation, not
    requirement text). List items and table rows produce one
    requirement each, with no further sentence splitting (they're
    typically already atomic). Paragraphs are sentence-split and each
    sentence is then compound-split.

    `local_scope` (Wave E item 1) is the precomputed product hint
    from the block's local context. Defaults to an empty list when
    called standalone (which is fine — `run_batch` falls back to
    text-level inference when the hint is empty).
    """
    if block.kind == "heading":
        return []
    local_scope = list(local_scope or [])

    candidates: list[tuple[str, bool]] = []  # (text, is_compound_split)

    if block.kind in ("list_item", "table_row", "table"):
        # Strip list-item prefix ("- Windows 10" -> "Windows 10")
        text = _strip_list_prefix(block.text)
        if text:
            candidates.append((text, False))
    else:
        for sentence in split_sentences(block.text):
            atoms = split_compound(sentence)
            if len(atoms) == 1:
                candidates.append((atoms[0], False))
            else:
                for a in atoms:
                    candidates.append((a, True))

    out: list[ExtractedRequirement] = []
    for text, is_compound in candidates:
        if not text or len(text) < 6:
            continue  # too short to be a real requirement
        classification, conf, reasons = classify_requirement(text)
        req_id = _make_requirement_id(
            document_id, block.location, text,
        )
        out.append(ExtractedRequirement(
            requirement_id=req_id,
            document_id=document_id,
            text=text,
            classification=classification,
            classification_confidence=conf,
            classification_reasons=reasons,
            source=block.location.model_copy(),
            parent_block_id=block.block_id,
            language=language,  # type: ignore[arg-type]
            is_compound_split=is_compound,
            user_edited=False,
            user_excluded=False,
            local_context_scope=local_scope,
        ))
    return out


def extract_requirements(
    doc: ParsedDocument, language: str = "en",
) -> list[ExtractedRequirement]:
    """Run extraction across every block in a parsed document.

    Anchor folding (Wave 6.1): when a paragraph ending in ':' is
    immediately followed by list_item blocks, each list item absorbs
    the anchor text. This preserves requirement context across
    list-anchor patterns common in RFPs:

        "Supported endpoints:"           +  "Windows 10"
        "Supported endpoints:"           +  "macOS 13+"

      becomes

        "Supported endpoints: Windows 10."
        "Supported endpoints: macOS 13+."

    Without this folding, the standalone "Windows 10" list items would
    classify as metadata; with it, they classify as technical and carry
    enough text for the verify pipeline to retrieve over.

    Scope hint pass (Wave E item 1): each emitted requirement is
    annotated with `local_context_scope` — the product_ids inferred
    from the requirement's preceding section heading + N=3 prior
    paragraphs within the same section. `run_batch` consults this
    when the requirement text alone names no product, preventing the
    "consensus collapse to inconclusive" failure mode.
    """
    local_scopes = _compute_local_scopes(doc)
    out: list[ExtractedRequirement] = []
    anchor: str | None = None
    for b in doc.blocks:
        if b.kind == "paragraph" and b.text.rstrip().endswith(":") \
                and len(b.text) < 200:
            anchor = b.text.rstrip().rstrip(":").strip()
            continue
        if b.kind == "list_item" and anchor:
            folded_text = f"{anchor}: {b.text.strip()}"
            if not folded_text.endswith("."):
                folded_text += "."
            out.extend(_emit_from_synthetic(
                folded_text, b, doc.document_id, language,
                is_compound=False, parent_block_id=b.block_id,
                local_scope=local_scopes.get(b.block_id, []),
            ))
            continue
        if b.kind != "list_item":
            anchor = None
        out.extend(extract_requirements_from_block(
            b, doc.document_id, language,
            local_scope=local_scopes.get(b.block_id, []),
        ))
    return out


def _compute_local_scopes(doc: ParsedDocument) -> dict[str, list[str]]:
    """For each block in `doc`, derive the product_ids that dominate
    the *local context* (the enclosing section title chain + the
    prior 3 blocks within the same section).

    Returns block_id → list[product_id]. Empty list when no product
    clearly dominates. Section-heading mentions are weighted 2× since
    a product named in the section title is a stronger semantic
    signal than the same name in a paragraph — RFP authors organize
    by product when they're being explicit about scope.

    A product "dominates" when its weighted count is at least 2 AND
    at least 2× the runner-up's count. This suppresses single
    paragraph mentions in long mixed-product RFPs while letting a
    single explicit heading carry through.
    """
    if not doc.blocks:
        return {}

    out: dict[str, list[str]] = {}
    section_chain: list[str] = []
    rolling: list[str] = []

    for b in doc.blocks:
        if b.kind == "heading":
            level = max(1, b.level)
            section_chain = section_chain[:level - 1]
            section_chain.append(b.text)
            rolling = []  # new section → reset rolling context
            continue

        # Combine: heading chain (weighted 2x) + rolling buffer.
        heading_counts = detect_products(" ".join(section_chain))
        rolling_counts = detect_products(" ".join(rolling))
        merged: dict[str, int] = {}
        for pid, n in heading_counts.items():
            merged[pid] = merged.get(pid, 0) + 2 * n
        for pid, n in rolling_counts.items():
            merged[pid] = merged.get(pid, 0) + n

        out[b.block_id] = _dominant_products(merged)

        rolling.append(b.text)
        if len(rolling) > 3:
            rolling.pop(0)
    return out


def _dominant_products(counts: dict[str, int]) -> list[str]:
    """Return the product_ids that dominate; empty when no clear winner.

    Rules (chosen for low false-positive rate on mixed-product RFPs):
      - Top product must have count >= 2 (single-mention products
        are too weak a signal).
      - Top product's count must be >= 2× the runner-up. Co-dominant
        products (e.g. "XSIAM and XDR both shall …") are returned
        together: every product within the 2× band of the top.

    Order is preserved per known_products() ordering for determinism.
    """
    if not counts:
        return []
    top_n = max(counts.values())
    if top_n < 2:
        return []
    band_min = max(2, top_n / 2)
    winners = {pid for pid, n in counts.items() if n >= band_min}
    # Return in ontology order for stable output across runs.
    return [pid for pid, _ in known_products() if pid in winners]


def _emit_from_synthetic(
    text: str, source_block: Block, document_id: str,
    language: str, is_compound: bool, parent_block_id: str,
    *, local_scope: list[str] | None = None,
) -> list[ExtractedRequirement]:
    """Emit a single ExtractedRequirement from a synthesised text
    (e.g. an anchor-folded list item). The source location points
    back to the original block."""
    if len(text) < 6:
        return []
    classification, conf, reasons = classify_requirement(text)
    req_id = _make_requirement_id(
        document_id, source_block.location, text,
    )
    return [ExtractedRequirement(
        requirement_id=req_id,
        document_id=document_id,
        text=text,
        classification=classification,
        classification_confidence=conf,
        classification_reasons=reasons + ["folded from preceding anchor"],
        source=source_block.location.model_copy(),
        parent_block_id=parent_block_id,
        language=language,  # type: ignore[arg-type]
        is_compound_split=is_compound,
        user_edited=False,
        user_excluded=False,
        local_context_scope=list(local_scope or []),
    )]


# ─── Helpers ───────────────────────────────────────────────────────


_LIST_PREFIX_STRIP = re.compile(
    r"^\s*(?:[-*•—]|\(?[a-zA-Z0-9]{1,3}[\.\)])\s+"
)


def _strip_list_prefix(text: str) -> str:
    return _LIST_PREFIX_STRIP.sub("", text).strip()


def _make_requirement_id(
    document_id: str, location: SourceLocation, text: str,
) -> str:
    h = hashlib.sha256()
    h.update(document_id.encode())
    h.update(f"p{location.page}_idx{location.paragraph_index}".encode())
    h.update(text.encode())
    return "req_" + h.hexdigest()[:16]


__all__ = [
    "split_sentences", "split_compound",
    "extract_requirements_from_block",
    "extract_requirements",
]
