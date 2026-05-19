/**
 * Wire types — re-exports from the OpenAPI-generated schema.
 *
 * The previous version of this file hand-mirrored the backend's
 * Pydantic models. That approach caught drift via runtime tests
 * but not at the type level — a renamed field would compile
 * cleanly and crash at runtime. Now the source of truth is
 * ``types.generated.ts``, regenerated from the FastAPI app's
 * ``/openapi.json`` via the ``generate:types`` npm script. A
 * server schema change → regen → TypeScript flags every consumer
 * that drifted.
 *
 * Workflow when the backend schema changes:
 *   1. ``python scripts/export_openapi.py``      (regenerate JSON)
 *   2. ``cd packages/web/frontend && npm run generate:types``
 *   3. Commit both files.
 *
 * CI should diff both artifacts against the committed versions and
 * fail if they drift.
 */
import type { components } from "./types.generated";

// ─── Required-field override ──────────────────────────────────────
//
// Pydantic models with ``default_factory=list`` (or similar) are
// marked "not required" in OpenAPI because a client doesn't NEED to
// send them. But the server ALWAYS populates them on responses. The
// generated TS therefore types them as `T | undefined`, which is
// correct for inputs but a footgun for response consumers — every
// access needs an extra null-guard.
//
// `WithRequired<T, K>` flips a set of keys from optional to required
// without changing their value type. We apply it to response types
// the UI consumes pervasively.
type WithRequired<T, K extends keyof T> =
  Omit<T, K> & { [P in K]-?: NonNullable<T[P]> };


export type Language = "en" | "pl";

export type SupportKind =
  components["schemas"]["VerifyResponse"]["overall_support_kind"];

export type ProductInfo = WithRequired<
  components["schemas"]["ProductInfo"], "aliases"
>;

export type Citation = WithRequired<
  components["schemas"]["Citation"],
  "breadcrumb" | "char_offset_start" | "char_offset_end"
>;

export type PerProductResult = components["schemas"]["PerProductResult"];
export type VerifyRequest = components["schemas"]["VerifyRequest"];
export type VerifyResponse = Omit<
  components["schemas"]["VerifyResponse"],
  "citations" | "per_product" | "product_scope"
> & {
  citations: Citation[];
  per_product: PerProductResult[];
  product_scope: string[];
};
export type GenerateRequest = components["schemas"]["GenerateRequest"];
export type GenerateResponse = Omit<
  components["schemas"]["GenerateResponse"], "product_scope"
> & {
  product_scope: string[];
};
export type RecommendRequest = components["schemas"]["RecommendRequest"];
export type RecommendCandidate =
  components["schemas"]["RecommendCandidate"];
export type RecommendResponse = Omit<
  components["schemas"]["RecommendResponse"], "candidates"
> & {
  candidates: RecommendCandidate[];
};
export type IntakeRequirement = WithRequired<
  components["schemas"]["IntakeRequirement"],
  "section_path" | "inferred_product_scope" | "is_excluded" | "page_number"
>;
export type IntakeResponse = Omit<
  components["schemas"]["IntakeResponse"], "requirements" | "warnings"
> & {
  requirements: IntakeRequirement[];
  warnings: string[];
};
export type BatchStartRequest =
  components["schemas"]["BatchStartRequest"];
export type BatchStartResponse =
  components["schemas"]["BatchStartResponse"];
export type BatchResultRow = Omit<
  components["schemas"]["BatchResultRow"],
  "section_path" | "citations"
> & {
  section_path: string[];
  citations: Citation[];
};
export type BatchProgress = Omit<
  components["schemas"]["BatchProgress"], "results"
> & {
  results: BatchResultRow[];
};
export type BatchState = BatchProgress["state"];
// Calibration health, bundle memory and version maps are always
// returned populated; flatten them for consumers.
type DiagRaw = components["schemas"]["DiagnosticsResponse"];
export type DiagnosticsResponse = WithRequired<
  DiagRaw,
  "versions" | "products_available" | "calibration_health"
> & {
  versions: {
    ir_version: number;
    chunker_version: number;
    rules_version: number;
    ontology_version: number;
    aliases_version: number;
  };
  calibration_health: {
    decisive_count: number;
    indecisive_count: number;
    avg_confidence_decisive: number;
    last_calibrated_at: string | null;
  };
  active_bundle_memory: {
    bundle_id: string | null;
    total_bytes: number;
    chunks_bytes?: number;
    postings_bytes?: number;
    vocab_bytes?: number;
    manifest_cache_bytes?: number;
    chunk_count?: number;
    lexical_built?: boolean;
    source?: string;
  } | null;
};

export type WhoamiResponse = components["schemas"]["WhoamiResponse"];
export type UsageRow = components["schemas"]["UsageRow"];
export type UsageResponse = Omit<
  components["schemas"]["UsageResponse"], "rows"
> & {
  rows: UsageRow[];
};

export type LatencyRow = components["schemas"]["LatencyRow"];
export type LatencyResponse = Omit<
  components["schemas"]["LatencyResponse"], "rows"
> & {
  rows: LatencyRow[];
};

// /sync/status comes from a separate sub-app. Its schemas aren't
// all exported through the same components map, so we keep a hand
// structural type here — fields use `unknown` where the UI doesn't
// need them.
export interface SyncStatusResponse {
  workspace: string;
  active: {
    bundle_id: string; switched_at: string; reason: string;
  } | null;
  previous: {
    bundle_id: string; switched_at: string; reason: string;
  } | null;
  recent_runs: Array<{
    run_id: string;
    action: string;
    status: string;
    started_at: string;
    finished_at: string | null;
    source_id: string | null;
  }>;
  latest_bundles: Array<Record<string, unknown>>;
  disk_usage_bytes: {
    sources: number;
    parsed: number;
    bundles: number;
    artifacts: number;
    total: number;
  };
  active_bundle_memory?: DiagnosticsResponse["active_bundle_memory"];
}

/**
 * Error class used by the fetch wrapper. Not part of the OpenAPI
 * schema (errors are FastAPI's default HTTPValidationError); this
 * is purely a frontend convenience.
 */
export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}
