"""Score alternative product options against a generated requirement set.

In alternative mode, the user supplies 2+ product options
(`AlternativeOption`). The orchestrator drafts requirements once,
then re-verifies each requirement against each option's product set.
The result is an OptionScore per option, suitable for a comparison
table in the export.

Scoring:
  coverage_score   = fraction of requirements where the option's
                     verdict is in {native, bundle, integration}
  gap_score        = fraction in {missing, partial} (1 - coverage)
  confidence_score = mean verify_confidence over the requirements

The recommendation is the option with highest coverage; ties broken
by confidence. The rationale string explains the choice in
locale-appropriate terms.
"""
from __future__ import annotations

from cortex_ir.analysis import AnalysisResult
from cortex_ir.types import Locale

from cortex_generate.draft import DraftedRequirement
from cortex_generate.ir import (
    AlternativeOption, GenerateCandidate, OptionScore, ProductComparison,
)
from cortex_generate.validate import VerifyAdapter, validate_drafts


def compute_option_score(
    option: AlternativeOption,
    drafts: list[DraftedRequirement],
    *,
    adapter: VerifyAdapter,
    language: Locale,
) -> tuple[OptionScore, list[GenerateCandidate]]:
    """Re-verify the draft set against this option's product list."""
    candidates = validate_drafts(
        drafts,
        adapter=adapter,
        product_scope=list(option.products),
        language=language,
    )
    n = len(candidates) or 1
    covering = sum(
        1 for c in candidates
        if c.verify_kind in {"native", "bundle", "integration"}
    )
    coverage = covering / n
    gap = 1.0 - coverage
    confidences = [
        c.verify_confidence for c in candidates
        if c.verify_confidence is not None
    ]
    mean_conf = sum(confidences) / len(confidences) if confidences else 0.0
    return OptionScore(
        option_id=option.id,
        option_label=option.label,
        coverage_score=coverage,
        gap_score=gap,
        confidence_score=mean_conf,
        notes=(
            f"{covering}/{n} requirements covered by this option."
        ),
    ), candidates


def build_comparison(
    options: list[AlternativeOption],
    drafts: list[DraftedRequirement],
    *,
    adapter: VerifyAdapter,
    language: Locale,
) -> tuple[ProductComparison, dict[str, list[GenerateCandidate]]]:
    """Score every option and pick a recommendation.

    Returns the comparison plus a dict {option_id: candidates} that
    the orchestrator may persist for the report.
    """
    scores: list[OptionScore] = []
    per_option_candidates: dict[str, list[GenerateCandidate]] = {}
    for opt in options:
        score, candidates = compute_option_score(
            opt, drafts, adapter=adapter, language=language,
        )
        scores.append(score)
        per_option_candidates[opt.id] = candidates

    # Pick recommendation: highest coverage, then highest confidence.
    ranked = sorted(
        scores,
        key=lambda s: (s.coverage_score, s.confidence_score),
        reverse=True,
    )
    winner = ranked[0]
    runner_up = ranked[1] if len(ranked) > 1 else None
    if runner_up is not None and abs(
        winner.coverage_score - runner_up.coverage_score
    ) < 1e-6 and abs(
        winner.confidence_score - runner_up.confidence_score
    ) < 1e-6:
        # Tie — defer recommendation to the DC
        recommendation_id: str | None = None
        rationale = _tie_rationale(winner, runner_up, language)
    else:
        recommendation_id = winner.option_id
        rationale = _recommendation_rationale(
            winner, runner_up, language,
        )

    return ProductComparison(
        options=scores,
        recommendation_id=recommendation_id,
        recommendation_rationale=rationale,
    ), per_option_candidates


def _recommendation_rationale(
    winner: OptionScore, runner_up: OptionScore | None, language: Locale,
) -> str:
    if language == "pl":
        s = (
            f"Wariant „{winner.option_label}” pokrywa "
            f"{winner.coverage_score:.0%} wymagań przy średniej "
            f"pewności {winner.confidence_score:.2f}."
        )
        if runner_up is not None:
            s += (
                f" Wariant alternatywny „{runner_up.option_label}” "
                f"osiąga {runner_up.coverage_score:.0%} pokrycia "
                f"({runner_up.confidence_score:.2f} pewności)."
            )
        s += " Ostateczny wybór wymaga walidacji Cortex DC."
        return s
    s = (
        f"Option '{winner.option_label}' covers "
        f"{winner.coverage_score:.0%} of requirements at mean "
        f"confidence {winner.confidence_score:.2f}."
    )
    if runner_up is not None:
        s += (
            f" Alternative '{runner_up.option_label}' achieves "
            f"{runner_up.coverage_score:.0%} coverage at "
            f"{runner_up.confidence_score:.2f}."
        )
    s += " Final choice requires Cortex DC validation."
    return s


def _tie_rationale(
    a: OptionScore, b: OptionScore, language: Locale,
) -> str:
    if language == "pl":
        return (
            f"Warianty „{a.option_label}” i „{b.option_label}” "
            f"mają identyczne wskaźniki pokrycia i pewności. "
            f"Ostateczna decyzja należy do Cortex DC."
        )
    return (
        f"Options '{a.option_label}' and '{b.option_label}' have "
        f"identical coverage and confidence scores. Cortex DC must "
        f"make the final selection."
    )
