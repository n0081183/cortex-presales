"""Render a GenerateResult as Markdown.

The export emits a self-contained, RFP-style document with:
  - title + functional description
  - resolved products + proposed categories
  - per-requirement table grouped by grounding label
  - alternative-mode comparison table (if present)
  - DC review notice

Locale-aware: PL/EN strings switch based on result.request.language.
"""
from __future__ import annotations

from cortex_generate.ir import (
    GenerateCandidate, GenerateResult, OptionScore, ProductComparison,
)


_GROUNDING_BADGE = {
    "strong": "🟢 strong",
    "moderate": "🟡 moderate",
    "weak": "🟠 weak",
    "unverifiable": "🔴 unverifiable",
}

_T_EN = {
    "title": "Generated RFP Requirements",
    "description_h": "Functional description",
    "resolved_products_h": "Resolved products",
    "proposed_categories_h": "Proposed categories",
    "summary_h": "Summary",
    "summary_counts": (
        "{n} total — {strong} strong, {moderate} moderate, "
        "{weak} weak, {unverifiable} unverifiable"
    ),
    "requirements_h": "Requirements",
    "comparison_h": "Alternative options — comparison",
    "comparison_columns": (
        "| Option | Coverage | Gap | Confidence | Notes |"
    ),
    "comparison_sep": "| --- | ---: | ---: | ---: | --- |",
    "recommendation": "Recommendation",
    "dc_notice_h": "⚠️ Requires Cortex Domain Consultant validation",
    "category": "Category",
    "capability": "Capability",
    "text": "Text",
    "rationale": "Rationale",
    "product_mapping": "Product mapping",
    "citations": "Citations",
    "verify": "VERIFY",
    "no_citations": "(no citations — weakly grounded)",
    "grounding": "Grounding",
    "grounding_reason": "Grounding note",
}

_T_PL = {
    "title": "Wygenerowane wymagania RFP",
    "description_h": "Opis funkcjonalny",
    "resolved_products_h": "Rozpoznane produkty",
    "proposed_categories_h": "Zaproponowane kategorie",
    "summary_h": "Podsumowanie",
    "summary_counts": (
        "{n} łącznie — {strong} silne, {moderate} średnie, "
        "{weak} słabe, {unverifiable} niezweryfikowane"
    ),
    "requirements_h": "Wymagania",
    "comparison_h": "Warianty alternatywne — porównanie",
    "comparison_columns": (
        "| Wariant | Pokrycie | Luka | Pewność | Uwagi |"
    ),
    "comparison_sep": "| --- | ---: | ---: | ---: | --- |",
    "recommendation": "Rekomendacja",
    "dc_notice_h": "⚠️ Wymaga walidacji przez Cortex DC",
    "category": "Kategoria",
    "capability": "Funkcja",
    "text": "Treść",
    "rationale": "Uzasadnienie",
    "product_mapping": "Mapowanie produktowe",
    "citations": "Cytaty",
    "verify": "VERIFY",
    "no_citations": "(brak cytatów — słabe ugruntowanie)",
    "grounding": "Ugruntowanie",
    "grounding_reason": "Uwaga o ugruntowaniu",
}


def _t(language: str) -> dict[str, str]:
    return _T_PL if language == "pl" else _T_EN


def _format_candidate(c: GenerateCandidate, t: dict[str, str]) -> str:
    badge = _GROUNDING_BADGE.get(c.grounding_label, c.grounding_label)
    verify_str = (
        f"`{c.verify_kind}` @ {c.verify_confidence:.2f}"
        if c.verify_kind is not None and c.verify_confidence is not None
        else "—"
    )
    mappings = ", ".join(
        f"{m.product_id}: {m.kind}" for m in c.product_mappings
    ) or "—"
    lines = [
        f"### {c.candidate_id}  ({badge})",
        "",
        f"- **{t['category']}**: `{c.category_id}` — "
        f"**{t['capability']}**: `{c.capability_id}`",
        f"- **{t['text']}**: {c.text}",
        f"- **{t['rationale']}**: {c.rationale}",
        f"- **{t['product_mapping']}**: {mappings}",
        f"- **{t['verify']}**: {verify_str}",
    ]
    if c.grounding_reason:
        lines.append(f"- **{t['grounding_reason']}**: {c.grounding_reason}")
    if c.citations:
        lines.append(f"- **{t['citations']}**:")
        for cit in c.citations:
            lines.append(
                f"   - [{cit.publication_id}/{cit.topic_id}]"
                f"({cit.source_url}) — “{cit.excerpt[:120]}”"
            )
    else:
        lines.append(f"- **{t['citations']}**: {t['no_citations']}")
    return "\n".join(lines) + "\n"


def _format_comparison(
    cmp: ProductComparison, t: dict[str, str],
) -> str:
    lines = [f"## {t['comparison_h']}", "", t["comparison_columns"],
             t["comparison_sep"]]
    for s in cmp.options:
        marker = ""
        if cmp.recommendation_id == s.option_id:
            marker = " ⭐"
        lines.append(
            f"| {s.option_label}{marker} | "
            f"{s.coverage_score:.0%} | {s.gap_score:.0%} | "
            f"{s.confidence_score:.2f} | {s.notes} |"
        )
    lines.append("")
    lines.append(f"**{t['recommendation']}**: {cmp.recommendation_rationale}")
    return "\n".join(lines) + "\n"


def render_markdown(result: GenerateResult) -> str:
    t = _t(result.request.language)
    counts = {
        "strong": 0, "moderate": 0, "weak": 0, "unverifiable": 0,
    }
    for r in result.requirements:
        counts[r.grounding_label] += 1
    n = len(result.requirements)

    sections: list[str] = [
        f"# {t['title']}",
        "",
        f"## {t['description_h']}",
        "",
        f"> {result.request.functional_description}",
        "",
        f"## {t['resolved_products_h']}",
        "",
        ", ".join(f"`{p}`" for p in result.resolved_products) or "—",
        "",
        f"## {t['proposed_categories_h']}",
        "",
        ", ".join(f"`{c}`" for c in result.proposed_categories) or "—",
        "",
        f"## {t['summary_h']}",
        "",
        t["summary_counts"].format(n=n, **counts),
        "",
        f"## {t['requirements_h']}",
        "",
    ]
    # Group by grounding strength, strong first
    for label in ("strong", "moderate", "weak", "unverifiable"):
        bucket = [r for r in result.requirements if r.grounding_label == label]
        if not bucket:
            continue
        for c in bucket:
            sections.append(_format_candidate(c, t))

    if result.comparison is not None:
        sections.append("")
        sections.append(_format_comparison(result.comparison, t))

    sections.append("")
    sections.append(f"## {t['dc_notice_h']}")
    sections.append("")
    sections.append(f"> {result.review_notice}")
    sections.append("")
    sections.append(
        f"_Run `{result.run_id}` · "
        f"{result.created_at.isoformat()}_"
    )

    return "\n".join(sections) + "\n"
