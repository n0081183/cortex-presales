"""VerifyEngine: orchestrates the 12-stage pipeline.

Each stage is invoked sequentially. The IR each stage emits is appended
to the audit log for full traceability.

Wave A additions:
  - After normalize, the orchestrator calls detect_scope_mismatch. If
    the requirement explicitly mentions products that aren't in the
    requested scope, stages 4-9 are skipped and an inconclusive
    verdict with reason="scope_mismatch" is emitted. This prevents
    answers from silently being relabelled to a product the user
    didn't ask about.
  - extract_evidence now receives the alias map so each EvidenceClaim
    can record its canonical_capability.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from cortex_audit.writer import AuditWriter
from cortex_corpus.manifest import ManifestStore
from cortex_indexstore.protocol import DenseIndex, LexicalIndex, Reranker
from cortex_ir.aliases import AliasMap
from cortex_ir.analysis import AnalysisResult, PerProductVerdict
from cortex_ir.ontology import ProductOntology
from cortex_ir.types import Locale, ProductId, SessionId, new_run_id, utcnow
from cortex_ir.version import IR_VERSION

from cortex_pipeline.stages.calibrate import (
    calibrate_verdicts, make_scope_mismatch_output,
)
from cortex_pipeline.stages.contradiction import scan_contradictions
from cortex_pipeline.stages.extract import extract_constraints
from cortex_pipeline.stages.extract_evidence import extract_evidence
from cortex_pipeline.stages.format_answer import format_answer
from cortex_pipeline.stages.format_markdown import format_markdown
from cortex_pipeline.stages.normalize import normalize_claim
from cortex_pipeline.stages.parse import parse_requirement
from cortex_pipeline.stages.query import build_query, detect_scope_mismatch
from cortex_pipeline.stages.rerank import rerank_chunks
from cortex_pipeline.stages.retrieve import hybrid_retrieve
from cortex_pipeline.stages.rule_validate import validate_rules
from cortex_pipeline.timeouts import StageTimeout, with_timeout
from cortex_pipeline.versioning_engine import engine_version


@dataclass(frozen=True)
class VerifyConfig:
    top_k_dense: int = 50
    top_k_lexical: int = 50
    rerank_top_k: int = 10
    rrf_k: int = 60
    # Wave C: thresholds re-scaled for Bayesian posterior confidence.
    # The posterior is concentrated when evidence agrees and diffuse
    # when it doesn't; the natural decision boundary sits lower than
    # the Wave-A weighted-sum scale.
    confidence_inconclusive_below: float = 0.45
    confidence_high_above: float = 0.70

    # Wave C: per-stage wall-clock timeout, in seconds. None or <=0
    # disables for that stage. Stages 4-9 (the retrieval/analysis
    # plateau) are the most likely to balloon on adversarial inputs.
    stage_timeout_query: float | None = 2.0
    stage_timeout_retrieve: float | None = 2.0
    stage_timeout_rerank: float | None = 2.0
    stage_timeout_extract_evidence: float | None = 2.0
    stage_timeout_rule_validate: float | None = 1.0
    stage_timeout_contradiction: float | None = 1.0


@dataclass
class VerifyOutput:
    result: AnalysisResult
    answer_text: str
    markdown: str


class VerifyEngine:
    def __init__(
        self,
        ontology: ProductOntology, aliases: AliasMap,
        dense: DenseIndex, lexical: LexicalIndex, reranker: Reranker,
        manifest: ManifestStore, audit: AuditWriter,
        config: VerifyConfig | None = None,
    ) -> None:
        self.ontology = ontology
        self.aliases = aliases
        self.dense = dense
        self.lexical = lexical
        self.reranker = reranker
        self.manifest = manifest
        self.audit = audit
        self.config = config or VerifyConfig()

    def verify(
        self, *,
        input_text: str, language: Locale,
        product_scope: list[ProductId],
        session_id: SessionId | None = None,
    ) -> VerifyOutput:
        run_id = new_run_id()
        now = utcnow()

        # Wave C: replay invariants. Emit a run_meta row at the start
        # of every run so that any past audit can be replayed and
        # compared against the running engine. The pseudo-stage name
        # 'run_meta' is reserved for this — never emitted by a real
        # pipeline stage.
        self.audit.append(
            run_id=run_id, stage="run_meta",
            ir={
                "engine_version": engine_version(),
                "ir_version": IR_VERSION,
                "input_text": input_text,
                "language": language,
                "product_scope": list(product_scope),
                "config": {
                    "top_k_dense": self.config.top_k_dense,
                    "top_k_lexical": self.config.top_k_lexical,
                    "rerank_top_k": self.config.rerank_top_k,
                    "rrf_k": self.config.rrf_k,
                    "confidence_inconclusive_below":
                        self.config.confidence_inconclusive_below,
                    "confidence_high_above": self.config.confidence_high_above,
                },
                "started_at": now.isoformat(),
            },
        )

        # Stage 1
        t0 = time.perf_counter()
        parsed = parse_requirement(run_id, input_text, language)
        self.audit.append(
            run_id=run_id, stage="parse", ir=parsed,
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )

        # Stage 2
        t0 = time.perf_counter()
        extracted = extract_constraints(parsed, self.ontology, self.aliases)
        self.audit.append(
            run_id=run_id, stage="extract", ir=extracted,
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )

        # Stage 3
        t0 = time.perf_counter()
        normalized = normalize_claim(extracted, self.aliases, self.ontology)
        self.audit.append(
            run_id=run_id, stage="normalize", ir=normalized,
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )

        # Wave A #4: scope mismatch short-circuit.
        t0 = time.perf_counter()
        mismatched, mentioned = detect_scope_mismatch(normalized, product_scope)
        if mismatched:
            calibration = make_scope_mismatch_output(product_scope, mentioned)
            self.audit.append(
                run_id=run_id, stage="scope_mismatch",
                ir={"mentioned": mentioned, "scope": product_scope},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )
            self.audit.append(
                run_id=run_id, stage="calibrate", ir=calibration,
                duration_ms=0,  # synthesised, no work done
            )
            return self._finalize(
                run_id, session_id, input_text, language, product_scope,
                calibration, now,
            )

        # Wave C: stages 4-9 are wrapped with per-stage timeouts. On
        # timeout, we synthesise an inconclusive(low_confidence) verdict
        # with a downgrade_reason that names the stage that exceeded
        # budget, then short-circuit.
        try:
            # Stage 4
            t0 = time.perf_counter()
            query = with_timeout(
                lambda: build_query(
                    normalized, product_scope=product_scope,
                    top_k_dense=self.config.top_k_dense,
                    top_k_lexical=self.config.top_k_lexical,
                ),
                timeout=self.config.stage_timeout_query, stage_name="query",
            )
            self.audit.append(
                run_id=run_id, stage="query", ir=query,
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

            # Stage 5
            t0 = time.perf_counter()
            hits = with_timeout(
                lambda: hybrid_retrieve(
                    query, self.dense, self.lexical, self.manifest,
                    rrf_k=self.config.rrf_k,
                ),
                timeout=self.config.stage_timeout_retrieve,
                stage_name="retrieve",
            )
            self.audit.append(
                run_id=run_id, stage="retrieve",
                ir={"hit_count": len(hits.hits),
                    "top": [(h.chunk_id, h.score) for h in hits.hits[:10]]},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

            # Stage 6
            t0 = time.perf_counter()
            ranked = with_timeout(
                lambda: rerank_chunks(
                    hits, self.reranker, top_k=self.config.rerank_top_k,
                ),
                timeout=self.config.stage_timeout_rerank, stage_name="rerank",
            )
            self.audit.append(
                run_id=run_id, stage="rerank",
                ir={"ranked": [(r.chunk_id, r.rerank_score) for r in ranked.ranked]},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

            # Stage 7
            t0 = time.perf_counter()
            claims = with_timeout(
                lambda: extract_evidence(ranked, normalized, self.aliases),
                timeout=self.config.stage_timeout_extract_evidence,
                stage_name="extract_evidence",
            )
            self.audit.append(
                run_id=run_id, stage="extract_evidence",
                ir={"claim_count": len(claims),
                    "by_rule": _count_by(c.rule_id for c in claims),
                    "by_capability": _count_by(
                        c.canonical_capability or "_none" for c in claims
                    )},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

            # Stage 8
            t0 = time.perf_counter()
            applications = with_timeout(
                lambda: validate_rules(claims, normalized),
                timeout=self.config.stage_timeout_rule_validate,
                stage_name="rule_validate",
            )
            self.audit.append(
                run_id=run_id, stage="rule_validate",
                ir={"application_count": len(applications),
                    "by_rule": _count_by(a.rule_id for a in applications)},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

            # Stage 9
            t0 = time.perf_counter()
            contradictions = with_timeout(
                lambda: scan_contradictions(claims),
                timeout=self.config.stage_timeout_contradiction,
                stage_name="contradiction",
            )
            self.audit.append(
                run_id=run_id, stage="contradiction_scan",
                ir={"contradiction_count": len(contradictions)},
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

        except StageTimeout as exc:
            # Fail-closed: timed-out stage means we never produced a
            # verdict on real evidence. Emit a low_confidence inconclusive
            # so the caller knows the system declined to answer.
            calibration = _timeout_calibration(product_scope, exc)
            self.audit.append(
                run_id=run_id, stage="stage_timeout",
                ir={"stage": exc.stage_name, "timeout_seconds": exc.timeout},
                duration_ms=int(exc.timeout * 1000),
            )
            self.audit.append(
                run_id=run_id, stage="calibrate", ir=calibration,
                duration_ms=0,
            )
            return self._finalize(
                run_id, session_id, input_text, language, product_scope,
                calibration, now,
            )

        # Stage 10
        t0 = time.perf_counter()
        calibration = calibrate_verdicts(
            ranked, claims, applications, contradictions, normalized,
            product_scope=product_scope,
            thresholds={
                "inconclusive_below": self.config.confidence_inconclusive_below,
                "high_confidence_above": self.config.confidence_high_above,
            },
        )
        self.audit.append(
            run_id=run_id, stage="calibrate", ir=calibration,
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )

        return self._finalize(
            run_id, session_id, input_text, language, product_scope,
            calibration, now,
        )

    def _finalize(
        self, run_id, session_id, input_text, language, product_scope,
        calibration, now,
    ) -> VerifyOutput:
        t0 = time.perf_counter()
        result = AnalysisResult(
            run_id=run_id, session_id=session_id, mode="verify",
            input_text=input_text, language=language,
            product_scope=product_scope,
            per_product=[
                PerProductVerdict(
                    product_id=r.product_id, support_kind=r.support_kind,
                    confidence=r.confidence, citations=r.citations,
                    rule_trace=r.rule_trace,
                    downgrade_reasons=r.downgrade_reasons,
                )
                for r in calibration.per_product
            ],
            overall_support_kind=calibration.overall_support_kind,
            overall_confidence=calibration.overall_confidence,
            requires_dc_review=calibration.requires_dc_review,
            created_at=now, completed_at=utcnow(),
        )
        self.audit.append(
            run_id=run_id, stage="analysis_result", ir=result,
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )
        answer_text = format_answer(result, locale=language)
        markdown = format_markdown(result, locale=language)
        return VerifyOutput(result=result, answer_text=answer_text, markdown=markdown)


def _count_by(items):
    out: dict[str, int] = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return out


def _timeout_calibration(
    product_scope: list[str], exc: StageTimeout,
) -> "CalibrationOutput":
    """Synthesise an inconclusive(low_confidence) verdict for every
    product in scope when a stage exceeds its timeout budget.

    Wave C: timeouts fail closed. The system never returns a verdict
    derived from partial pipeline state — partial results would hide
    silent failure modes.
    """
    from cortex_pipeline.ir import CalibrationOutput, VerdictReasoning
    reason_text = (
        f"stage '{exc.stage_name}' exceeded {exc.timeout:.2f}s timeout"
    )
    reasonings = [
        VerdictReasoning(
            product_id=pid,
            support_kind="inconclusive",
            confidence=0.0,
            inconclusive_reason="low_confidence",
            requires_dc_review=True,
            citations=[],
            rule_trace=[],
            downgrade_reasons=[reason_text],
            unresolved_terms=[],
            confidence_components={
                "rerank": 0.0, "agreement": 0.0,
                "recency": 0.0, "coverage": 0.0,
                "posterior_top": 0.0,
            },
            contradictions=[],
        )
        for pid in product_scope
    ]
    return CalibrationOutput(
        per_product=reasonings,
        overall_support_kind="inconclusive",
        overall_confidence=0.0,
        requires_dc_review=True,
    )
