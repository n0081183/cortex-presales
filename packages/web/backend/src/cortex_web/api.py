"""FastAPI app for the Cortex Presales web UI.

Mounts:
  * `/sync/*` — read-only status (from Wave K `cortex_sync.status_api`)
  * `/api/*` — verify/generate/recommend/intake/batch endpoints
  * `/` and `/assets/*` — static SPA from `frontend/dist` (when built)

Pattern: each endpoint validates its input via Pydantic schemas, calls
the underlying package code, and shapes the response for the UI. The
heavy lifting (verify, generate, batch) lives in the packages — this
module is the thin HTTP boundary.

CORS is enabled for `http://localhost:5173` (Vite dev server) so the
frontend can hit the server during development. In production the
SPA is served from the same origin and CORS doesn't matter.
"""
from __future__ import annotations

import logging
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastapi import (
    Depends, FastAPI, File, Form, HTTPException, Query, UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.ontology import load_ontology
from cortex_intake.docx_parser import parse_docx
from cortex_intake.pdf import parse_pdf
from cortex_intake.persistence import BatchStore
from cortex_ir.version import (
    ALIASES_VERSION, CHUNKER_VERSION, IR_VERSION,
    ONTOLOGY_VERSION, RULES_VERSION,
)

from cortex_sync.factory import VerifyEngineFactory
from cortex_sync.status_api import build_app as build_status_app
from cortex_sync.workspace import Workspace

from cortex_web.audit_user import record_web_request
from cortex_web.auth import (
    AuthContext, TokenRegistry, get_auth, require_admin,
)
from cortex_web.batch_runner import BatchRunner, new_batch_id
from cortex_web.i18n import t as i18n_t
from cortex_web.recommend import recommend_products
from cortex_web.schemas import (
    BatchProgress, BatchResultRow, BatchStartRequest, BatchStartResponse,
    Citation, DiagnosticsResponse, GenerateRequest, GenerateResponse,
    IntakeRequirement, IntakeResponse, LatencyResponse, LatencyRow,
    PerProductResult, ProductInfo, RecommendRequest, RecommendResponse,
    UsageResponse, UsageRow, VerifyRequest, VerifyResponse, WhoamiResponse,
)


log = logging.getLogger(__name__)


MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
ALLOWED_UPLOAD_EXTS = {".pdf", ".docx"}


# ─── App factory ────────────────────────────────────────────────────


def build_app(
    workspace: Workspace,
    *,
    ontology_path: Path,
    aliases_path: Path,
    manifest_schema_path: Path,
    audit_schema_path: Path,
    static_dir: Path | None = None,
    enable_cors_dev: bool = False,
) -> FastAPI:
    """Build the web API.

    `workspace` is the sync workspace whose active.txt points at the
    bundle the engine will load. `static_dir` is where the SPA bundle
    lives (if provided, served at /); leave None during dev.

    ``enable_cors_dev`` defaults to ``False`` for safety. When True it
    allows the Vite dev server (``http://localhost:5173``) to call the
    API with credentials. Production servers should never set this.
    Security response headers (CSP, X-Frame-Options, etc.) are always
    on; they degrade gracefully behind a reverse proxy that may set
    its own.
    """
    audit_path = workspace.root / ".web-audit.sqlite"
    audit = AuditWriter.open(audit_path, audit_schema_path)
    ontology = load_ontology(ontology_path)
    aliases = load_aliases(aliases_path)
    factory = VerifyEngineFactory(
        workspace=workspace,
        ontology=ontology, aliases=aliases, audit=audit,
        manifest_schema_path=manifest_schema_path,
    )
    batch_store_path = workspace.root / "batch_store.sqlite"
    batch_runner = BatchRunner(
        batch_store_path, get_engine=factory.get_engine,
    )

    app = FastAPI(
        title="Cortex Presales — Web API",
        description="Full backend for the web UI (verify/generate/"
                    "recommend/intake/batch). Read-only sync status "
                    "lives at /sync/* (mounted sub-app).",
        version="1.0.0",
    )

    # Build the auth registry from the process environment at app-
    # build time. The dependency reads it back via request.app.state
    # so tests can swap a fresh registry per fixture.
    app.state.token_registry = TokenRegistry.from_env()

    # Security response headers — always on. setdefault() is used so a
    # reverse proxy that already sets stricter values wins. The CSP is
    # deliberately permissive of 'unsafe-inline' style because the
    # Vite-built SPA inlines critical CSS; if the SPA is rebuilt
    # without inline styles, tighten this to remove 'unsafe-inline'.
    @app.middleware("http")
    async def _security_headers(request, call_next):  # noqa: ANN001
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'",
        )
        return response

    # Offline-first network gate. Only generate + sync paths open an
    # online window; everything else (verify, recommend, intake,
    # batch, admin, whoami, diagnostics, products) runs offline. Any
    # outbound httpx.Client built via cortex_observability.gated_client
    # will raise OfflineModeViolation if invoked from an offline path.
    _online_path_prefixes = ("/api/generate", "/sync")

    @app.middleware("http")
    async def _network_gate(request, call_next):  # noqa: ANN001
        from cortex_observability.network_gate import _permitted
        is_online = any(
            request.url.path.startswith(p)
            for p in _online_path_prefixes
        )
        token = _permitted.set(is_online)
        try:
            return await call_next(request)
        finally:
            _permitted.reset(token)

    if enable_cors_dev:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173"],
            allow_credentials=True,
            allow_methods=["*"], allow_headers=["*"],
        )

    # Sub-mount the read-only status API. We `include_router` instead
    # of `app.mount("/sync", ...)` because the latter would prefix-
    # strip and produce /sync/sync/status. The status sub-app's
    # routes already carry their `/sync/` prefix internally.
    status_subapp = build_status_app(workspace, factory=factory)
    app.include_router(status_subapp.router)

    # ── /api/products ──

    @app.get("/api/products", response_model=list[ProductInfo])
    def list_products(
        auth: AuthContext = Depends(get_auth),
    ) -> list[ProductInfo]:
        """Products available in the ontology, for the multi-select.

        Aliases combine the product's own `aliases` field with the
        AliasMap's cluster entries, deduped. Display name follows the
        product's PL/EN labels — the UI picks one based on the user's
        chosen language on each render.
        """
        out: list[ProductInfo] = []
        for entry in ontology.products:
            from_map = _aliases_for(aliases, entry.id)
            merged_aliases = sorted({
                *(entry.aliases or []),
                *from_map,
            })
            out.append(ProductInfo(
                product_id=entry.id,
                display_name=entry.label_en,
                aliases=merged_aliases,
            ))
        return out

    # ── /api/whoami ──

    @app.get("/api/whoami", response_model=WhoamiResponse)
    def whoami(auth: AuthContext = Depends(get_auth)) -> WhoamiResponse:
        """Identity of the caller.

        UI surfaces ``user_id`` in the top bar and renders the Admin
        link iff ``is_admin`` is true. ``auth_disabled`` flips when
        the server has no tokens configured (dev mode), so the UI
        can render a "no auth" indicator instead of a misleading
        username.
        """
        return WhoamiResponse(
            user_id=auth.user_id,
            auth_disabled=auth.auth_disabled,
            is_admin=auth.is_admin,
        )

    # ── /api/diagnostics ──

    @app.get("/api/diagnostics", response_model=DiagnosticsResponse)
    def diagnostics(
        auth: AuthContext = Depends(get_auth),
    ) -> DiagnosticsResponse:
        mem = None
        try:
            mem = factory.memory_estimate()
        except Exception:  # noqa: BLE001
            mem = None
        # Calibration health: read audit log for last 24h.
        calibration = _calibration_health_summary(audit)
        products = [
            ProductInfo(
                product_id=p.id,
                display_name=p.label_en,
                aliases=sorted({
                    *(p.aliases or []),
                    *_aliases_for(aliases, p.id),
                }),
            )
            for p in ontology.products
        ]
        return DiagnosticsResponse(
            versions={
                "ir_version": IR_VERSION,
                "chunker_version": CHUNKER_VERSION,
                "rules_version": RULES_VERSION,
                "ontology_version": ONTOLOGY_VERSION,
                "aliases_version": ALIASES_VERSION,
            },
            active_bundle_memory=mem,
            products_available=products,
            calibration_health=calibration,
        )

    # ── /api/admin/usage ──

    @app.get("/api/admin/usage", response_model=UsageResponse)
    def admin_usage(
        window_hours: int = 24,
        auth: AuthContext = Depends(require_admin),
    ) -> UsageResponse:
        """Per-user, per-endpoint usage rollup over the last
        ``window_hours`` (default 24h, max 720h ≈ 30 days).

        Reads ``audit_log`` rows where ``stage='web_request'``
        — the Wave-N audit stamping puts user_id and endpoint in
        the IR JSON. We parse it back here and group.

        Admin-gated via :func:`require_admin`. Returns 403 if the
        caller isn't in ``CORTEX_WEB_ADMINS``.
        """
        if window_hours < 1 or window_hours > 720:
            raise HTTPException(
                status_code=422,
                detail="window_hours must be in [1, 720]",
            )
        return _aggregate_usage(audit, window_hours)

    # ── /api/admin/latency ──

    @app.get("/api/admin/latency", response_model=LatencyResponse)
    def admin_latency(
        window_hours: int = 24,
        auth: AuthContext = Depends(require_admin),
    ) -> LatencyResponse:
        """Per-endpoint latency histogram (p50/p95/avg/count) over
        the last ``window_hours`` (default 24h, max 720h).

        Reads ``audit_log`` web_request rows; the Wave-Q timing
        wrapper stamps ``duration_ms`` into each row's IR JSON.
        Rows missing duration_ms (e.g. older Wave-N data) are
        skipped — they don't contribute to the histogram.

        Admin-gated via :func:`require_admin`.
        """
        if window_hours < 1 or window_hours > 720:
            raise HTTPException(
                status_code=422,
                detail="window_hours must be in [1, 720]",
            )
        return _aggregate_latency(audit, window_hours)

    # ── /api/verify ──

    @app.post("/api/verify", response_model=VerifyResponse)
    def verify_endpoint(
        req: VerifyRequest,
        auth: AuthContext = Depends(get_auth),
    ) -> VerifyResponse:
        _validate_product_scope(req.product_scope, ontology, req.language)
        try:
            engine = factory.get_engine()
        except RuntimeError:
            raise HTTPException(
                status_code=503,
                detail=i18n_t("verify.no_active_bundle", req.language),
            )
        _t0 = time.perf_counter()
        out = engine.verify(
            input_text=req.input_text, language=req.language,
            product_scope=req.product_scope,
        )
        elapsed_ms = int((time.perf_counter() - _t0) * 1000)
        # Stamp support_kind + confidence into the audit row's extra
        # so the calibration_health diagnostic (and any future
        # admin views) can read them without re-running verify.
        record_web_request(
            audit, auth, endpoint="verify", run_id=out.result.run_id,
            duration_ms=elapsed_ms,
            extra={
                "language": req.language,
                "product_scope": list(req.product_scope),
                "support_kind": out.result.overall_support_kind,
                "confidence": out.result.overall_confidence,
            },
        )
        return _verify_result_to_response(out, req, factory)

    # ── /api/generate ──

    @app.post("/api/generate", response_model=GenerateResponse)
    def generate_endpoint(
        req: GenerateRequest,
        auth: AuthContext = Depends(get_auth),
    ) -> GenerateResponse:
        _validate_product_scope(req.product_scope, ontology, req.language)
        try:
            engine = factory.get_engine()
        except RuntimeError:
            raise HTTPException(
                status_code=503,
                detail=i18n_t("verify.no_active_bundle", req.language),
            )
        # Run a verify first (the draft is grounded in the verify result),
        # then run the generate engine to produce the draft text.
        from cortex_generate.orchestrator import GenerateEngine
        gen = GenerateEngine(
            verify_engine=engine, audit=audit,
            ontology=ontology, aliases=aliases,
        )
        _t0 = time.perf_counter()
        draft = gen.generate(
            input_text=req.input_text, language=req.language,
            product_scope=req.product_scope,
        )
        elapsed_ms = int((time.perf_counter() - _t0) * 1000)
        record_web_request(
            audit, auth, endpoint="generate", run_id=draft.draft_id,
            duration_ms=elapsed_ms,
            extra={
                "language": req.language,
                "product_scope": list(req.product_scope),
            },
        )
        return GenerateResponse(
            draft_id=draft.draft_id,
            input_text=req.input_text, language=req.language,
            product_scope=req.product_scope,
            draft_text=draft.draft_text,
            draft_markdown=draft.draft_markdown,
            requires_dc_review=draft.requires_dc_review,
            completed_at=_utc_iso(),
        )

    # ── /api/recommend ──

    @app.post("/api/recommend", response_model=RecommendResponse)
    def recommend_endpoint(
        req: RecommendRequest,
        auth: AuthContext = Depends(get_auth),
    ) -> RecommendResponse:
        try:
            engine = factory.get_engine()
        except RuntimeError:
            raise HTTPException(
                status_code=503,
                detail=i18n_t("recommend.no_active_bundle", req.language),
            )
        _t0 = time.perf_counter()
        candidates = recommend_products(
            engine, input_text=req.input_text,
            language=req.language, top_k=req.top_k,
        )
        elapsed_ms = int((time.perf_counter() - _t0) * 1000)
        # Recommend has no run_id (no verify result); we use a derived
        # tag so audit rows can still be joined by user_id/time.
        record_web_request(
            audit, auth, endpoint="recommend",
            run_id=f"recommend_{uuid.uuid4().hex[:12]}",
            duration_ms=elapsed_ms,
            extra={
                "language": req.language,
                "top_k": req.top_k,
                "candidate_count": len(candidates),
            },
        )
        return RecommendResponse(
            input_text=req.input_text, language=req.language,
            candidates=candidates,
            completed_at=_utc_iso(),
        )

    # In-memory intake cache: maps intake_id → (parsed_document,
    # original_extracted_requirements). The user uploads → parses
    # → reviews → starts a batch. The batch handler needs the
    # ParsedDocument to call BatchStore.create_batch, which is the
    # only public API that registers a new batch.
    # Cache lifetime is process-only; intake_ids that aren't run
    # within a process session get GC'd implicitly on restart.
    intake_cache: dict[str, tuple] = {}

    # ── /api/intake/upload ──

    @app.post("/api/intake/upload", response_model=IntakeResponse)
    def intake_upload(
        file: UploadFile = File(...),
        language: str = Form("en"),
        auth: AuthContext = Depends(get_auth),
    ) -> IntakeResponse:
        if language not in ("en", "pl"):
            raise HTTPException(status_code=422, detail="invalid language")
        filename = file.filename or "upload.bin"
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_UPLOAD_EXTS:
            raise HTTPException(
                status_code=415,
                detail=i18n_t(
                    "intake.unsupported_format", language, ext=ext,
                ),
            )
        # Bounded read.
        tmpdir = Path(tempfile.mkdtemp(prefix="cortex-intake-"))
        try:
            tmp_path = tmpdir / filename
            size = 0
            with open(tmp_path, "wb") as f:
                while True:
                    chunk = file.file.read(64 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=i18n_t(
                                "intake.upload_too_large", language,
                                limit_mb=MAX_UPLOAD_BYTES // (1024 * 1024),
                            ),
                        )
                    f.write(chunk)
            _t0 = time.perf_counter()
            try:
                if ext == ".pdf":
                    doc = parse_pdf(tmp_path)
                else:
                    doc = parse_docx(tmp_path)
            except Exception as e:  # noqa: BLE001
                raise HTTPException(
                    status_code=422,
                    detail=i18n_t(
                        "intake.parse_failed", language, reason=str(e),
                    ),
                ) from e
            # Run the real extractor to get ExtractedRequirements,
            # then project to the wire IntakeRequirement.
            from cortex_intake.segment import extract_requirements
            extracted = extract_requirements(doc, language=language)
            requirements = _project_to_intake_requirements(
                doc, extracted, ontology,
            )
            elapsed_ms = int((time.perf_counter() - _t0) * 1000)
            intake_id = "intake_" + uuid.uuid4().hex[:16]
            # Cache for /api/batch/run.
            intake_cache[intake_id] = (doc, extracted)
            record_web_request(
                audit, auth, endpoint="intake_upload", run_id=intake_id,
                duration_ms=elapsed_ms,
                extra={
                    "language": language,
                    "source_filename": doc.source_filename,
                    "page_count": doc.page_count,
                    "requirement_count": len(requirements),
                },
            )
            return IntakeResponse(
                intake_id=intake_id,
                document_id=doc.document_id,
                source_filename=doc.source_filename,
                page_count=doc.page_count,
                requirement_count=len(requirements),
                requirements=requirements,
                warnings=list(doc.warnings),
            )
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    # ── /api/batch/run ──

    @app.post("/api/batch/run", response_model=BatchStartResponse)
    def batch_run(
        req: BatchStartRequest,
        auth: AuthContext = Depends(get_auth),
    ) -> BatchStartResponse:
        _t0 = time.perf_counter()
        _validate_product_scope(
            req.default_product_scope, ontology, req.language,
        )
        # Look up the cached parsed_document + original extracted
        # requirements from the upload step. Apply user edits
        # (text changes + exclusions) before persisting.
        cached = intake_cache.get(req.intake_id)
        if cached is None:
            # The intake either expired (server restart) or never
            # existed. We fall back to synthesizing a minimal
            # ParsedDocument from the wire rows — sufficient for
            # batch verification, though the document_id won't match
            # the original parse.
            doc, base_extracted = _synthesize_parsed_doc(
                req.intake_id, req.requirements, req.language,
            )
        else:
            doc, base_extracted = cached

        # Apply user edits: map by requirement_id, override text
        # and user_excluded fields from the wire request.
        wire_by_id = {r.requirement_id: r for r in req.requirements}
        edited: list = []
        excluded = 0
        for er in base_extracted:
            override = wire_by_id.get(er.requirement_id)
            if override is None:
                # Original requirement that the UI didn't echo back:
                # exclude it (defensive — user may have deleted it).
                continue
            if override.is_excluded:
                excluded += 1
                # Still include in the batch so the store knows about
                # it; the runner skips user_excluded=True rows.
                er = er.model_copy(update={
                    "text": override.text,
                    "user_excluded": True,
                    "user_edited": override.text != er.text,
                })
            elif override.text != er.text:
                er = er.model_copy(update={
                    "text": override.text, "user_edited": True,
                })
            edited.append(er)
        queued = sum(
            1 for er in edited
            if er.classification == "technical" and not er.user_excluded
        )

        store = BatchStore.open(batch_runner.store_path)
        try:
            batch_id = store.create_batch(parsed=doc, requirements=edited)
        finally:
            try:
                store._conn.close()  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass

        batch_runner.start(
            batch_id=batch_id, total=queued,
            default_product_scope=list(req.default_product_scope),
        )
        record_web_request(
            audit, auth, endpoint="batch_run", run_id=batch_id,
            duration_ms=int((time.perf_counter() - _t0) * 1000),
            extra={
                "language": req.language,
                "default_product_scope": list(req.default_product_scope),
                "queued": queued, "excluded": excluded,
                "total": len(req.requirements),
            },
        )
        return BatchStartResponse(
            batch_id=batch_id, total=len(req.requirements),
            excluded=excluded, queued=queued,
        )

    # ── /api/batch/{batch_id} ──

    @app.get("/api/batch/{batch_id}", response_model=BatchProgress)
    def batch_status(
        batch_id: str,
        auth: AuthContext = Depends(get_auth),
    ) -> BatchProgress:
        record = batch_runner.get_progress(batch_id)
        if record is None:
            raise HTTPException(
                status_code=404,
                detail=i18n_t(
                    "batch.not_found", "en", batch_id=batch_id,
                ),
            )
        # Read verify results from the store — the runner saves them
        # there directly via store.save_verify_result, so this is the
        # source of truth for completed rows.
        store = BatchStore.open(batch_runner.store_path)
        try:
            results = store.list_verify_results(batch_id)
            requirements = store.list_requirements(
                batch_id, include_excluded=True,
            )
        finally:
            try:
                store._conn.close()  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass
        req_map = {r.requirement_id: r for r in requirements}
        rows: list[BatchResultRow] = []
        for res in results:
            r_meta = req_map.get(res.requirement_id)
            text = r_meta.text if r_meta else ""
            section_path: list[str] = []
            citations = [
                Citation(
                    citation_id=f"cite_{i:03d}",
                    chunk_id=c.get("topic_id", "") + "_" + str(i),
                    publication_id=c.get("publication_id", ""),
                    source_url=c.get("source_url", ""),
                    breadcrumb=[],
                    snippet=c.get("excerpt", "") or "",
                    matched_text=None,
                    char_offset_start=0, char_offset_end=0,
                )
                for i, c in enumerate(res.citations)
            ]
            rows.append(BatchResultRow(
                requirement_id=res.requirement_id,
                requirement_text=text,
                section_path=section_path,
                support_kind=res.support_kind,
                confidence=res.confidence,
                inconclusive_reason=res.inconclusive_reason,
                requires_dc_review=res.requires_dc_review,
                answer_text=res.answer_text,
                answer_markdown=res.markdown,
                citations=citations,
                completed_at=res.completed_at.isoformat(),
            ))
        return BatchProgress(
            batch_id=batch_id, state=record.state,
            total=record.total, completed=record.completed,
            failed=record.failed,
            started_at=record.started_at,
            finished_at=record.finished_at,
            error_msg=record.error_msg, results=rows,
        )

    # ── /api/batch/{batch_id}/stream ──

    @app.get("/api/batch/{batch_id}/stream")
    async def batch_stream(
        batch_id: str,
        auth: AuthContext = Depends(get_auth),
    ):
        """Server-Sent Events feed for live batch progress.

        Wire format follows the SSE spec: each event is a block of
        ``event: <name>\\n`` / ``data: <json>\\n\\n`` lines.

        Events emitted:
          * ``state`` — ``{state: "running"|"completed"|"failed"}``
          * ``progress`` — ``{completed: int, total: int,
              requirement_id: str}``
          * ``row`` — full ``BatchResultRow`` payload (hydrated here
              from the BatchStore, not from the worker thread). The
              UI appends this to its results table progressively.
          * ``done`` — terminal sentinel. The server then closes the
              connection.

        On unknown batch_id we 404 immediately rather than streaming
        empty events forever; that matches the polling endpoint's
        behavior.
        """
        record = batch_runner.get_progress(batch_id)
        if record is None:
            raise HTTPException(
                status_code=404,
                detail=i18n_t(
                    "batch.not_found", "en", batch_id=batch_id,
                ),
            )

        import asyncio
        import json as _json

        subscriber = batch_runner.subscribe(batch_id)
        loop = asyncio.get_running_loop()

        def _format_event(name: str, payload: dict) -> str:
            # Newlines inside data: lines split SSE events, so we
            # rely on json's default escaping (no raw newlines).
            return f"event: {name}\ndata: {_json.dumps(payload)}\n\n"

        def _fetch_row(req_id: str) -> dict | None:
            store = BatchStore.open(batch_runner.store_path)
            try:
                results = store.list_verify_results(batch_id)
                requirements = store.list_requirements(
                    batch_id, include_excluded=True,
                )
            finally:
                try:
                    store._conn.close()  # noqa: SLF001
                except Exception:  # noqa: BLE001
                    pass
            row = next(
                (r for r in results if r.requirement_id == req_id),
                None,
            )
            if row is None:
                return None
            text = next(
                (r.text for r in requirements
                 if r.requirement_id == req_id),
                "",
            )
            return {
                "requirement_id": row.requirement_id,
                "requirement_text": text,
                "section_path": [],
                "support_kind": row.support_kind,
                "confidence": row.confidence,
                "inconclusive_reason": row.inconclusive_reason,
                "requires_dc_review": row.requires_dc_review,
                "answer_text": row.answer_text,
                "answer_markdown": row.markdown,
                "citations": [
                    {
                        "citation_id": f"cite_{i:03d}",
                        "chunk_id": c.get("topic_id", "") + "_" + str(i),
                        "publication_id": c.get("publication_id", ""),
                        "source_url": c.get("source_url", ""),
                        "breadcrumb": [],
                        "snippet": c.get("excerpt", "") or "",
                        "matched_text": None,
                        "char_offset_start": 0,
                        "char_offset_end": 0,
                    }
                    for i, c in enumerate(row.citations)
                ],
                "completed_at": row.completed_at.isoformat(),
            }

        async def event_stream():
            # Emit an immediate initial-state event so clients can
            # render at-rest UI (counters, current state) on subscribe
            # — without waiting for the next progress tick.
            yield _format_event("state", {"state": record.state})
            yield _format_event("progress", {
                "completed": record.completed,
                "total": record.total,
                "requirement_id": "",
            })
            try:
                while True:
                    # Pull next event with a short timeout so we can
                    # send periodic keep-alive comments (": ping\n\n")
                    # that prevent intermediate proxies from dropping
                    # the connection during quiet periods.
                    try:
                        event = await loop.run_in_executor(
                            None,
                            lambda: subscriber.get(timeout=15),
                        )
                    except Exception:  # queue.Empty
                        yield ": ping\n\n"
                        continue
                    etype = event["type"]
                    if etype == "done":
                        yield _format_event("done", {})
                        break
                    if etype == "row":
                        hydrated = _fetch_row(event["requirement_id"])
                        if hydrated is not None:
                            yield _format_event("row", hydrated)
                        continue
                    if etype == "state":
                        yield _format_event(
                            "state", {"state": event["state"]},
                        )
                        continue
                    if etype == "progress":
                        yield _format_event("progress", {
                            "completed": event["completed"],
                            "total": event["total"],
                            "requirement_id": event["requirement_id"],
                        })
                        continue
            finally:
                batch_runner.unsubscribe(batch_id, subscriber)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                # Disable buffering for Nginx-style proxies — they
                # otherwise hold SSE chunks until the response ends.
                "X-Accel-Buffering": "no",
                "Cache-Control": "no-cache",
            },
        )

    # ── /api/batch/{batch_id}/export ──

    @app.get(
        "/api/batch/{batch_id}/export",
        response_class=PlainTextResponse,
    )
    def batch_export_markdown(
        batch_id: str,
        auth: AuthContext = Depends(get_auth),
    ) -> str:
        """Markdown export. Reads from the BatchStore (durable record)
        rather than the in-memory progress so the export survives a
        server restart."""
        store = BatchStore.open(batch_runner.store_path)
        try:
            batch = store.get_batch(batch_id)
            if batch is None:
                raise HTTPException(
                    status_code=404,
                    detail=i18n_t(
                        "batch.not_found", "en", batch_id=batch_id,
                    ),
                )
            results = store.list_verify_results(batch_id)
            requirements = store.list_requirements(
                batch_id, include_excluded=False,
            )
        finally:
            try:
                store._conn.close()  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass
        # Render a self-contained markdown report. We don't depend on
        # cortex_intake.export.render_markdown_report (which has a
        # different opinionated layout) — the UI's export aims to be
        # paste-into-Word friendly, with explicit Polish/English
        # headings, and per-requirement evidence sections.
        # Single source of truth: the compact renderer in
        # cortex_intake.export. The CLI's `export --format compact`
        # emits identical bytes (asserted by a golden-file test).
        from cortex_intake.export import _render_compact
        return _render_compact(batch, requirements, results)

    # ── Static SPA ──

    if static_dir is not None and static_dir.exists():
        # Mount last so /api and /sync routes win.
        app.mount(
            "/", StaticFiles(directory=str(static_dir), html=True),
            name="spa",
        )
    else:
        # Frontend not built yet. Return a helpful HTML dev-mode page
        # at / so users know the API is up and how to build the UI.
        from fastapi.responses import HTMLResponse

        _missing_dir = str(static_dir) if static_dir else "(not configured)"

        @app.get("/", include_in_schema=False)
        async def _dev_index() -> HTMLResponse:  # noqa: RUF029
            return HTMLResponse(
                status_code=200,
                content=f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8">
<title>Cortex Presales — API running</title>
<style>
  body {{ font-family: system-ui, sans-serif; max-width: 640px;
         margin: 80px auto; padding: 0 20px; color: #1a1a1a; }}
  h1   {{ font-size: 1.4rem; margin-bottom: 0.25rem; }}
  code {{ background: #f3f4f6; padding: 2px 6px; border-radius: 4px;
         font-size: 0.9rem; }}
  pre  {{ background: #f3f4f6; padding: 12px 16px; border-radius: 8px;
         overflow-x: auto; }}
  .ok  {{ color: #16a34a; font-weight: 600; }}
  .warn{{ color: #d97706; }}
  a    {{ color: #2563eb; }}
</style>
</head>
<body>
<h1>Cortex Presales</h1>
<p class="ok">&#x2713; API is running</p>
<p class="warn">&#x26a0; Frontend (React SPA) has not been built yet.</p>
<p>The REST API is fully operational at
   <a href="/api/whoami"><code>/api/whoami</code></a> and
   <a href="/docs"><code>/docs</code></a>.</p>
<p>To build the UI, run:</p>
<pre>cd packages/web/frontend
npm ci
npm run build
# then restart the server</pre>
<p>Or with Make (from the repo root):</p>
<pre>make frontend-build
make serve</pre>
<p>Expected frontend dist directory:<br>
   <code>{_missing_dir}</code></p>
</body>
</html>
""",
            )

    return app


# ─── Helpers ────────────────────────────────────────────────────────


def _aliases_for(aliases, product_id: str) -> list[str]:
    """Flatten the AliasMap clusters into a single alias list for one
    product, deduplicated and case-preserved as authored."""
    out: list[str] = []
    for c in aliases.clusters:
        if c.canonical != product_id:
            continue
        out.extend(c.en or [])
        out.extend(c.pl or [])
        out.extend(getattr(c, "vendor_marketing", []) or [])
    # Stable order, deduped.
    seen: set[str] = set()
    dedup: list[str] = []
    for a in out:
        if a not in seen:
            seen.add(a)
            dedup.append(a)
    return dedup


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_product_scope(
    scope: list[str], ontology, language: str,
) -> None:
    known = {p.id for p in ontology.products}
    for pid in scope:
        if pid not in known:
            raise HTTPException(
                status_code=422,
                detail=i18n_t(
                    "verify.unknown_product", language, product_id=pid,
                ),
            )


def _verify_result_to_response(
    out, req: VerifyRequest, factory: VerifyEngineFactory,
) -> VerifyResponse:
    """Map the pipeline's VerifyOutput to the wire VerifyResponse.

    Citations live per-product in the AnalysisResult; for the UI we
    flatten them into a single deduped list (the evidence panel
    shows them all in one place) AND keep the per-product hit count
    via PerProductResult.citation_count.
    """
    result = out.result
    seen_chunks: set[str] = set()
    citations: list[Citation] = []
    for pp in result.per_product:
        for c in pp.citations:
            if c.chunk_id in seen_chunks:
                continue
            seen_chunks.add(c.chunk_id)
            span = c.matched_span or (0, 0)
            citations.append(Citation(
                citation_id=f"cite_{c.chunk_id[:12]}",
                chunk_id=c.chunk_id,
                publication_id=c.publication_id,
                source_url=str(c.source_url),
                breadcrumb=list(c.breadcrumb),
                snippet=c.excerpt,
                matched_text=None,
                char_offset_start=span[0],
                char_offset_end=span[1],
            ))
    completed_at = (
        result.completed_at.isoformat()
        if result.completed_at else _utc_iso()
    )
    return VerifyResponse(
        run_id=result.run_id,
        bundle_id=factory.current_bundle_id() or "",
        input_text=req.input_text, language=req.language,
        product_scope=list(req.product_scope),
        overall_support_kind=result.overall_support_kind,
        overall_confidence=result.overall_confidence,
        requires_dc_review=result.requires_dc_review,
        answer_text=out.answer_text,
        answer_markdown=out.markdown,
        per_product=[
            PerProductResult(
                product_id=p.product_id,
                support_kind=p.support_kind,
                confidence=p.confidence,
                citation_count=len(p.citations),
            )
            for p in result.per_product
        ],
        citations=citations,
        completed_at=completed_at,
    )


def _project_to_intake_requirements(
    doc, extracted, ontology,
) -> list[IntakeRequirement]:
    """Project ExtractedRequirement → wire IntakeRequirement.

    Only emits technical, non-excluded requirements. Walks the doc's
    block list to derive a section_path for each requirement based on
    the heading stack at the block's position.
    """
    from cortex_intake.batch import infer_product_scope as _infer_scope

    # block_id → section_path (list of heading texts)
    section_path_by_block: dict[str, list[str]] = {}
    stack: list[tuple[int, str]] = []
    for block in doc.blocks:
        if block.kind == "heading":
            while stack and stack[-1][0] >= block.level:
                stack.pop()
            stack.append((block.level, block.text.strip()))
        section_path_by_block[block.block_id] = [s for _, s in stack]

    out: list[IntakeRequirement] = []
    for er in extracted:
        if er.classification != "technical" or er.user_excluded:
            continue
        try:
            inferred = _infer_scope(er.text, default=[]) or []
        except Exception:  # noqa: BLE001
            inferred = []
        out.append(IntakeRequirement(
            requirement_id=er.requirement_id,
            text=er.text,
            section_path=section_path_by_block.get(er.parent_block_id, []),
            inferred_product_scope=inferred,
            page_number=getattr(er.source, "page_number", None),
            is_excluded=False,
        ))
    return out


def _synthesize_parsed_doc(
    intake_id: str, requirements: list[IntakeRequirement], language: str,
):
    """Build a minimal ParsedDocument + list[ExtractedRequirement]
    from wire rows. Used when /api/batch/run is called after the
    intake cache has expired (e.g. server restart).

    The resulting document_id won't match the original parse, but
    it satisfies BatchStore.create_batch's contract well enough for
    the batch to run.
    """
    from datetime import datetime, timezone
    from cortex_intake.ir import (
        Block, ExtractedRequirement, ParsedDocument, SourceLocation,
    )

    blocks: list[Block] = []
    extracted: list[ExtractedRequirement] = []
    for i, r in enumerate(requirements):
        block_id = f"blk_{intake_id[-8:]}_{i:04d}"
        loc = SourceLocation(
            page=r.page_number,
            paragraph_index=i,
            char_start=0, char_end=len(r.text),
            section_path=list(r.section_path or []),
        )
        blocks.append(Block(
            block_id=block_id, kind="paragraph",
            text=r.text, location=loc,
        ))
        extracted.append(ExtractedRequirement(
            requirement_id=r.requirement_id,
            document_id=intake_id,
            text=r.text,
            classification="technical",
            classification_confidence=0.5,
            classification_reasons=["synthesized_from_wire"],
            source=loc,
            parent_block_id=block_id,
            language=language,  # type: ignore[arg-type]
            local_context_scope=list(r.inferred_product_scope or []),
        ))
    doc = ParsedDocument(
        document_id=intake_id,
        source_filename=f"{intake_id}.synth",
        source_format="docx",  # arbitrary; not used downstream
        parsed_at=datetime.now(timezone.utc),
        blocks=blocks, sections=[], page_count=None,
        used_ocr=False, warnings=[],
    )
    return doc, extracted


def _aggregate_usage(
    audit: AuditWriter, window_hours: int,
) -> "UsageResponse":
    """Group ``audit_log`` web_request rows by (user_id, endpoint).

    Returns rows sorted by descending count for stable display. The
    JSON parse is defensive — a corrupt row contributes to ``total``
    only if it has the required keys.
    """
    import json as _json
    from cortex_web.schemas import UsageResponse, UsageRow
    sql = (
        "SELECT ir_json FROM audit_log "
        "WHERE stage = 'web_request' "
        f"AND created_at > datetime('now', '-{window_hours} hours')"
    )
    try:
        with audit.connect() as conn:
            rows = conn.execute(sql).fetchall()
    except Exception:  # noqa: BLE001
        rows = []
    counts: dict[tuple[str, str], int] = {}
    total = 0
    for r in rows:
        try:
            payload = _json.loads(r[0])
        except Exception:  # noqa: BLE001
            continue
        uid = payload.get("user_id")
        ep = payload.get("endpoint")
        if not isinstance(uid, str) or not isinstance(ep, str):
            continue
        counts[(uid, ep)] = counts.get((uid, ep), 0) + 1
        total += 1
    sorted_rows = sorted(
        (
            UsageRow(user_id=u, endpoint=e, count=c)
            for (u, e), c in counts.items()
        ),
        key=lambda r: (-r.count, r.user_id, r.endpoint),
    )
    return UsageResponse(
        window_hours=window_hours, total=total, rows=sorted_rows,
    )


def _aggregate_latency(
    audit: AuditWriter, window_hours: int,
) -> "LatencyResponse":
    """Compute per-endpoint p50/p95/avg/count latency.

    Reads ``audit_log`` web_request rows in the window, groups
    ``duration_ms`` by endpoint, and returns a histogram-friendly
    summary. Rows missing duration_ms (e.g. older Wave-N writes
    before Wave Q added timing) are skipped — they don't contribute
    to any bucket.

    Percentile computation uses a numpy-free nearest-rank approach:
    ``sorted_arr[int(p * (n-1))]``. For n=1 this returns the single
    sample as both p50 and p95; that's the right behavior for tiny
    samples (avoids divide-by-zero or interpolation artifacts).

    Sorted by descending count so the busiest endpoints render at
    the top of the chart.
    """
    import json as _json
    from cortex_web.schemas import LatencyResponse, LatencyRow
    sql = (
        "SELECT ir_json FROM audit_log "
        "WHERE stage = 'web_request' "
        f"AND created_at > datetime('now', '-{window_hours} hours')"
    )
    try:
        with audit.connect() as conn:
            rows = conn.execute(sql).fetchall()
    except Exception:  # noqa: BLE001
        rows = []
    buckets: dict[str, list[float]] = {}
    for r in rows:
        try:
            payload = _json.loads(r[0])
        except Exception:  # noqa: BLE001
            continue
        ep = payload.get("endpoint")
        dur = payload.get("duration_ms")
        if not isinstance(ep, str):
            continue
        if not isinstance(dur, (int, float)):
            continue
        buckets.setdefault(ep, []).append(float(dur))
    latency_rows: list[LatencyRow] = []
    for ep, samples in buckets.items():
        sorted_samples = sorted(samples)
        n = len(sorted_samples)
        p50 = sorted_samples[int(0.50 * (n - 1))]
        p95 = sorted_samples[int(0.95 * (n - 1))]
        avg = sum(sorted_samples) / n
        latency_rows.append(LatencyRow(
            endpoint=ep, count=n,
            p50_ms=round(p50, 2),
            p95_ms=round(p95, 2),
            avg_ms=round(avg, 2),
        ))
    latency_rows.sort(key=lambda r: (-r.count, r.endpoint))
    return LatencyResponse(
        window_hours=window_hours, rows=latency_rows,
    )


def _calibration_health_summary(audit: AuditWriter) -> dict:
    """Last-24h calibration snapshot.

    Reads ``audit_log`` rows where ``stage='web_request'`` and the
    payload's ``endpoint`` is ``verify`` (Wave-Q stamps the verdict
    + confidence into the row's IR JSON). Counts decisive verdicts
    vs inconclusive ones, plus mean confidence over decisive runs.

    Before Wave Q this used ``audit._conn`` (AttributeError —
    AuditWriter doesn't keep a persistent connection) and a
    non-existent ``verify_runs`` table, so the diagnostic has been
    silently returning zeros since Wave M. The Wave-Q fix correctly
    queries the audit log via the writer's ``connect()`` context
    manager and parses verdict info from the IR JSON.

    Conservative on errors — returns a zero-shape so the diagnostics
    panel never breaks because of an audit issue.
    """
    import json as _json
    zero = {
        "decisive_count": 0,
        "indecisive_count": 0,
        "avg_confidence_decisive": 0.0,
        "last_calibrated_at": None,
    }
    try:
        with audit.connect() as conn:
            rows = conn.execute(
                "SELECT ir_json FROM audit_log "
                "WHERE stage = 'web_request' "
                "AND created_at > datetime('now', '-1 day')"
            ).fetchall()
    except Exception:  # noqa: BLE001
        return zero
    decisive_kinds = ("native", "addon", "unsupported")
    decisive_confidences: list[float] = []
    indecisive_count = 0
    for r in rows:
        try:
            p = _json.loads(r[0])
        except Exception:  # noqa: BLE001
            continue
        if p.get("endpoint") != "verify":
            continue
        sk = p.get("support_kind")
        if sk in decisive_kinds:
            conf = p.get("confidence")
            if isinstance(conf, (int, float)):
                decisive_confidences.append(float(conf))
        elif sk == "inconclusive":
            indecisive_count += 1
    avg = (
        sum(decisive_confidences) / len(decisive_confidences)
        if decisive_confidences else 0.0
    )
    return {
        "decisive_count": len(decisive_confidences),
        "indecisive_count": indecisive_count,
        "avg_confidence_decisive": round(avg, 4),
        "last_calibrated_at": None,
    }


def _json_or_empty_list(s: str | None) -> list:
    import json
    if not s:
        return []
    try:
        v = json.loads(s)
        return v if isinstance(v, list) else []
    except (json.JSONDecodeError, TypeError):
        return []
