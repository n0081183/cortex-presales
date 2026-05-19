/**
 * SSE client built on `fetch` + ReadableStream.
 *
 * The standard `EventSource` API has a hard limitation: it can't
 * send custom headers. With bearer auth in front of /api/* we'd
 * need to put the token in a query string (it then ends up in
 * server logs and browser history) or use a polyfill dependency.
 * Both are worse than implementing the wire format directly — SSE
 * is ~40 lines.
 *
 * Spec subset implemented:
 *   * Events are blocks separated by ``\n\n``.
 *   * Each block has one or more ``event:`` and ``data:`` lines.
 *   * ``data:`` lines accumulate (joined with newlines).
 *   * Lines starting with ``:`` are comments (e.g. ``: ping``).
 *
 * Not implemented: ``id:`` (we don't reconnect), ``retry:`` (same).
 *
 * Usage:
 *   const ctrl = new AbortController();
 *   for await (const evt of streamSSE(url, { signal: ctrl.signal })) {
 *     dispatch(evt);
 *     if (evt.event === "done") break;
 *   }
 *   ctrl.abort();  // best-effort cleanup
 *
 * Auth: we inject the bearer token from the same AuthSink the
 * regular API client uses, so this stays consistent with the
 * 401-handling flow.
 */
import { __getAuthSink } from "@/auth";
import { ApiError } from "./types";

export interface SSEEvent {
  event: string;
  data: string;
}

export async function* streamSSE(
  url: string,
  init: RequestInit = {},
): AsyncIterable<SSEEvent> {
  const sink = __getAuthSink();
  const token = sink?.getToken();
  const headers = new Headers(init.headers);
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  headers.set("Accept", "text/event-stream");

  let resp: Response;
  try {
    resp = await fetch(url, { ...init, headers });
  } catch (e) {
    throw new ApiError(0, e, "network");
  }
  if (resp.status === 401) {
    sink?.onUnauthorized();
    throw new ApiError(401, null, "unauthorized");
  }
  if (!resp.ok) {
    throw new ApiError(resp.status, null, `HTTP ${resp.status}`);
  }
  if (!resp.body) {
    throw new ApiError(0, null, "no response body");
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        // Stream ended without an explicit ``done`` event — yield
        // any final fully-formed event we may still have.
        const tail = parseBlock(buffer);
        if (tail) yield tail;
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      // SSE separator is exactly two newlines. We split, keeping
      // the trailing partial block in the buffer.
      let idx: number;
      while ((idx = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        const parsed = parseBlock(block);
        if (parsed) yield parsed;
      }
    }
  } finally {
    try {
      reader.cancel();
    } catch {
      // ignored — already closed
    }
  }
}

function parseBlock(block: string): SSEEvent | null {
  if (block.length === 0) return null;
  let eventName = "message";
  const dataLines: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith(":")) continue; // comment / keep-alive
    if (line.startsWith("event:")) {
      eventName = line.slice("event:".length).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice("data:".length).trim());
    }
  }
  if (dataLines.length === 0 && eventName === "message") return null;
  return { event: eventName, data: dataLines.join("\n") };
}
