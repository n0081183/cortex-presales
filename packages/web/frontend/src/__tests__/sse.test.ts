/**
 * SSE consumer tests.
 *
 * The streamSSE helper is built on fetch + ReadableStream so we
 * test it by mocking fetch with a synthetic stream. JSDOM's
 * ReadableStream lets us push chunks programmatically and assert
 * the helper parses block-by-block, handles partial lines, and
 * yields events in order.
 *
 * Spec subset under test:
 *   * Events separated by blank line (\n\n) yield in order.
 *   * Chunks split mid-event are buffered until complete.
 *   * Comment lines (": ping") are ignored.
 *   * Multiple data: lines in one block accumulate.
 *   * The 401 path surfaces an ApiError(401).
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { streamSSE } from "@/api/sse";
import { ApiError } from "@/api/types";

function sseStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  let i = 0;
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      if (i < chunks.length) {
        controller.enqueue(encoder.encode(chunks[i++]));
      } else {
        controller.close();
      }
    },
  });
}

async function collect<T>(iter: AsyncIterable<T>): Promise<T[]> {
  const out: T[] = [];
  for await (const item of iter) out.push(item);
  return out;
}

describe("streamSSE", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it("yields well-formed events in order", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      sseStream([
        "event: state\ndata: {\"state\":\"running\"}\n\n",
        "event: progress\ndata: {\"completed\":1,\"total\":3}\n\n",
        "event: done\ndata: {}\n\n",
      ]),
      { status: 200, headers: { "content-type": "text/event-stream" }},
    )));
    const events = await collect(streamSSE("/api/batch/x/stream"));
    expect(events.map((e) => e.event)).toEqual([
      "state", "progress", "done",
    ]);
    expect(JSON.parse(events[1].data)).toEqual({
      completed: 1, total: 3,
    });
  });

  it("buffers events split across chunks", async () => {
    // First chunk has the head of the second event, second chunk
    // has the tail. The parser must hold the head until the tail
    // arrives.
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      sseStream([
        "event: state\ndata: {\"state\":\"running\"}\n\nevent: pro",
        "gress\ndata: {\"completed\":2,\"total\":5}\n\n",
      ]),
      { status: 200, headers: { "content-type": "text/event-stream" }},
    )));
    const events = await collect(streamSSE("/api/batch/x/stream"));
    expect(events.map((e) => e.event)).toEqual(["state", "progress"]);
    expect(JSON.parse(events[1].data)).toEqual({
      completed: 2, total: 5,
    });
  });

  it("ignores comment / keep-alive lines", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      sseStream([
        ": ping\n\n",
        "event: state\ndata: {\"state\":\"running\"}\n\n",
      ]),
      { status: 200, headers: { "content-type": "text/event-stream" }},
    )));
    const events = await collect(streamSSE("/api/batch/x/stream"));
    expect(events).toHaveLength(1);
    expect(events[0].event).toBe("state");
  });

  it("surfaces 401 via ApiError and notifies the auth sink", async () => {
    const onUnauthorized = vi.fn();
    // Set up an auth sink so streamSSE can call onUnauthorized.
    const { __setAuthSink } = await import("@/auth");
    __setAuthSink({
      getToken: () => "expired-tok",
      onUnauthorized,
      onWhoami: () => {},
    });
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response("", { status: 401 }),
    ));
    let caught: unknown;
    try {
      for await (const _ of streamSSE("/api/batch/x/stream")) {
        // Should not reach.
      }
    } catch (e) {
      caught = e;
    }
    expect(caught).toBeInstanceOf(ApiError);
    expect((caught as ApiError).status).toBe(401);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    __setAuthSink(null);
  });

  it("attaches the bearer token from the auth sink", async () => {
    const { __setAuthSink } = await import("@/auth");
    __setAuthSink({
      getToken: () => "good-tok",
      onUnauthorized: () => {},
      onWhoami: () => {},
    });
    const fetchSpy = vi.fn(
      async (_url: string, _init?: RequestInit) => new Response(
        sseStream(["event: done\ndata: {}\n\n"]),
        { status: 200, headers: { "content-type": "text/event-stream" }},
      ),
    );
    vi.stubGlobal("fetch", fetchSpy);
    await collect(streamSSE("/api/batch/x/stream"));
    // The Headers object that fetch received should carry the token.
    const init = fetchSpy.mock.calls[0][1] as RequestInit;
    const headers = init.headers as Headers;
    expect(headers.get("Authorization")).toBe("Bearer good-tok");
    expect(headers.get("Accept")).toBe("text/event-stream");
    __setAuthSink(null);
  });
});
