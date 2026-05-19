"""Stage 11: format a human-readable answer (PL / EN)."""
from __future__ import annotations

from cortex_ir.analysis import AnalysisResult
from cortex_ir.types import Locale

_TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "header":   "Requirement analyzed: {input}",
        "scope":    "Products in scope: {scope}",
        "overall":  "Overall verdict: {verdict} (confidence {conf:.2f})",
        "per_head": "Per-product findings:",
        "product":  "  {pid}: {sk} (confidence {conf:.2f})",
        "ev_head":  "    Evidence ({n} citations):",
        "ev_line":  "      - {excerpt} [{url}]",
        "dc":       ("NOTE: This recommendation requires Cortex Domain "
                     "Consultant review before customer presentation."),
        "reason":   "    Reason: {r}",
        "unres":    "    Unresolved terms: {terms}",
    },
    "pl": {
        "header":   "Analiza wymagania: {input}",
        "scope":    "Produkty w zakresie: {scope}",
        "overall":  "Werdykt ogólny: {verdict} (pewność {conf:.2f})",
        "per_head": "Wyniki per produkt:",
        "product":  "  {pid}: {sk} (pewność {conf:.2f})",
        "ev_head":  "    Dowody ({n} cytatów):",
        "ev_line":  "      - {excerpt} [{url}]",
        "dc":       ("UWAGA: Rekomendacja wymaga przeglądu przez "
                     "Cortex Domain Consultant przed prezentacją klientowi."),
        "reason":   "    Powód: {r}",
        "unres":    "    Nierozpoznane pojęcia: {terms}",
    },
}


def format_answer(result: AnalysisResult, locale: Locale | None = None) -> str:
    loc = locale or result.language
    t = _TEMPLATES.get(loc, _TEMPLATES["en"])
    lines: list[str] = [
        t["header"].format(input=result.input_text),
        t["scope"].format(scope=", ".join(result.product_scope)),
        t["overall"].format(
            verdict=result.overall_support_kind, conf=result.overall_confidence,
        ),
    ]
    if result.requires_dc_review:
        lines.append("")
        lines.append(t["dc"])
    lines.append("")
    lines.append(t["per_head"])
    for pp in result.per_product:
        lines.append(t["product"].format(
            pid=pp.product_id, sk=pp.support_kind, conf=pp.confidence,
        ))
        if pp.downgrade_reasons:
            lines.append(t["reason"].format(r="; ".join(pp.downgrade_reasons)))
        if pp.citations:
            lines.append(t["ev_head"].format(n=len(pp.citations)))
            for cite in pp.citations[:3]:
                excerpt = cite.excerpt[:120]
                lines.append(t["ev_line"].format(
                    excerpt=excerpt, url=cite.source_url,
                ))
    return "\n".join(lines)
