/**
 * Thin fetch wrapper for the Cortex Presales API.
 *
 * Conventions:
 *   * JSON in, JSON out for everything except markdown export
 *     (text/plain) and file uploads (multipart).
 *   * Errors throw `ApiError` carrying the parsed `detail` field
 *     from the server when present. Callers (React Query) get
 *     typed errors via the `meta` channel.
 *   * Base URL: same-origin by default; Vite's dev proxy forwards
 *     /api and /sync to the FastAPI server on :8765.
 */
import { __getAuthSink } from "@/auth";

import {
  ApiError,
  BatchProgress,
  BatchStartResponse,
  DiagnosticsResponse,
  GenerateResponse,
  IntakeResponse,
  Language,
  LatencyResponse,
  ProductInfo,
  RecommendResponse,
  SyncStatusResponse,
  UsageResponse,
  VerifyResponse,
} from "./types";

const BASE_URL = ""; // same-origin (Vite proxy handles /api and /sync)

/** Wraps fetch with auth + JSON parsing + error normalization. */
async function request<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  // Pull the current token from the AuthProvider sink. If a token
  // is set, attach an Authorization header. Otherwise the request
  // goes naked; the server's auth-disabled mode will accept it.
  const sink = __getAuthSink();
  const token = sink?.getToken();
  const headers = new Headers(init.headers);
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  let resp: Response;
  try {
    resp = await fetch(BASE_URL + path, { ...init, headers });
  } catch (e) {
    throw new ApiError(0, e, "network");
  }
  if (resp.status === 401) {
    // Surface to the AuthProvider so it can clear the bad token and
    // re-prompt. We still throw an ApiError so the caller's error
    // path renders something meaningful.
    sink?.onUnauthorized();
    throw new ApiError(401, null, "unauthorized");
  }
  if (!resp.ok) {
    let detail: unknown = null;
    try {
      detail = await resp.json();
    } catch {
      // Non-JSON error body.
    }
    const message =
      (detail && typeof detail === "object" && "detail" in detail
        ? String((detail as { detail: unknown }).detail)
        : `HTTP ${resp.status}`);
    throw new ApiError(resp.status, detail, message);
  }
  if (resp.status === 204) return undefined as T;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    return (await resp.json()) as T;
  }
  return (await resp.text()) as unknown as T;
}

const jsonHeaders = { "Content-Type": "application/json" };

export const api = {
  /** GET /api/products */
  listProducts(): Promise<ProductInfo[]> {
    return request<ProductInfo[]>("/api/products");
  },

  /** GET /api/whoami */
  async whoami(): Promise<{ user_id: string; auth_disabled: boolean; is_admin: boolean }> {
    const result = await request<{
      user_id: string; auth_disabled: boolean; is_admin: boolean;
    }>("/api/whoami");
    // Pipe back through the AuthProvider so the Layout indicator
    // updates without needing a separate hook chain.
    __getAuthSink()?.onWhoami(result);
    return result;
  },

  /** GET /api/admin/usage?window_hours=N */
  usage(windowHours: number): Promise<UsageResponse> {
    const w = encodeURIComponent(String(windowHours));
    return request<UsageResponse>(`/api/admin/usage?window_hours=${w}`);
  },

  /** GET /api/admin/latency?window_hours=N */
  latency(windowHours: number): Promise<LatencyResponse> {
    const w = encodeURIComponent(String(windowHours));
    return request<LatencyResponse>(
      `/api/admin/latency?window_hours=${w}`,
    );
  },

  /** GET /api/diagnostics */
  diagnostics(): Promise<DiagnosticsResponse> {
    return request<DiagnosticsResponse>("/api/diagnostics");
  },

  /** GET /sync/status */
  syncStatus(): Promise<SyncStatusResponse> {
    return request<SyncStatusResponse>("/sync/status");
  },

  /** POST /api/verify */
  verify(payload: {
    input_text: string;
    language: Language;
    product_scope: string[];
  }): Promise<VerifyResponse> {
    return request<VerifyResponse>("/api/verify", {
      method: "POST",
      headers: jsonHeaders,
      body: JSON.stringify(payload),
    });
  },

  /** POST /api/generate */
  generate(payload: {
    input_text: string;
    language: Language;
    product_scope: string[];
  }): Promise<GenerateResponse> {
    return request<GenerateResponse>("/api/generate", {
      method: "POST",
      headers: jsonHeaders,
      body: JSON.stringify(payload),
    });
  },

  /** POST /api/recommend */
  recommend(payload: {
    input_text: string;
    language: Language;
    top_k?: number;
  }): Promise<RecommendResponse> {
    return request<RecommendResponse>("/api/recommend", {
      method: "POST",
      headers: jsonHeaders,
      body: JSON.stringify({ top_k: 5, ...payload }),
    });
  },

  /** POST /api/intake/upload — multipart */
  intakeUpload(file: File, language: Language): Promise<IntakeResponse> {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("language", language);
    return request<IntakeResponse>("/api/intake/upload", {
      method: "POST",
      body: fd,
    });
  },

  /** POST /api/batch/run */
  batchRun(payload: {
    intake_id: string;
    language: Language;
    default_product_scope: string[];
    requirements: Array<{
      requirement_id: string;
      text: string;
      section_path: string[];
      inferred_product_scope: string[];
      page_number: number | null;
      is_excluded: boolean;
    }>;
  }): Promise<BatchStartResponse> {
    return request<BatchStartResponse>("/api/batch/run", {
      method: "POST",
      headers: jsonHeaders,
      body: JSON.stringify(payload),
    });
  },

  /** GET /api/batch/{id} */
  batchStatus(batchId: string): Promise<BatchProgress> {
    return request<BatchProgress>(`/api/batch/${batchId}`);
  },

  /** GET /api/batch/{id}/export — returns markdown text */
  batchExport(batchId: string): Promise<string> {
    return request<string>(`/api/batch/${batchId}/export`);
  },
};
