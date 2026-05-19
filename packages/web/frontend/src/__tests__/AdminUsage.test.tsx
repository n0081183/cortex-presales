/**
 * AdminUsage tests.
 *
 * Asserts the Wave-P admin dashboard:
 *   * The "Admin" link appears in the Layout top bar when the
 *     authenticated user is an admin, and not otherwise.
 *   * The page renders one row per (user_id, endpoint) tuple, sorted
 *     by descending count.
 *   * SVG bars are sized proportionally to count / max(count).
 *   * Switching the window selector triggers a new fetch with the
 *     correct ``window_hours`` query param.
 *   * Empty-row payload renders the empty state, not a blank chart.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";

import { App } from "@/App";
import { renderWithProviders } from "@/test-utils/render";

function mockBackend(opts: {
  is_admin?: boolean;
  usage?: { window_hours: number; total: number; rows: Array<{
    user_id: string; endpoint: string; count: number;
  }> };
} = {}) {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const fetchFn = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url.endsWith("/api/whoami")) {
      return new Response(
        JSON.stringify({
          user_id: opts.is_admin ? "admin-user" : "regular-user",
          auth_disabled: false,
          is_admin: opts.is_admin ?? false,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }
    if (url.endsWith("/api/products")) {
      return new Response(
        JSON.stringify([]),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }
    if (url.includes("/api/admin/usage")) {
      return new Response(
        JSON.stringify(opts.usage ?? {
          window_hours: 24, total: 0, rows: [],
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }
    return new Response("{}", { status: 200 });
  });
  return { fetchFn, calls };
}

describe("Admin link visibility", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it("shows the Admin link in the top bar when whoami.is_admin is true", async () => {
    const { fetchFn } = mockBackend({ is_admin: true });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "test-token",
      initialEntries: ["/verify"],
    });
    await waitFor(() => {
      expect(screen.getByTestId("mode-tab-admin")).toBeInTheDocument();
    });
  });

  it("hides the Admin link for non-admin users", async () => {
    const { fetchFn } = mockBackend({ is_admin: false });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "test-token",
      initialEntries: ["/verify"],
    });
    // Wait long enough for whoami to resolve and the layout to
    // settle, then assert the admin link is still absent.
    await waitFor(() =>
      expect(screen.getByTestId("session-signed-in")).toBeInTheDocument(),
    );
    expect(screen.queryByTestId("mode-tab-admin")).not.toBeInTheDocument();
  });
});

describe("AdminUsage page", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  const SAMPLE_USAGE = {
    window_hours: 24,
    total: 6,
    rows: [
      { user_id: "alice", endpoint: "verify", count: 3 },
      { user_id: "bob", endpoint: "verify", count: 2 },
      { user_id: "alice", endpoint: "batch_run", count: 1 },
    ],
  };

  it("renders one bar row per (user, endpoint) and the total", async () => {
    const { fetchFn } = mockBackend({
      is_admin: true, usage: SAMPLE_USAGE,
    });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "admin-token",
      initialEntries: ["/admin"],
    });
    await waitFor(() => {
      expect(screen.getByTestId("usage-chart")).toBeInTheDocument();
    });
    const rows = screen.getAllByTestId("usage-row");
    expect(rows).toHaveLength(3);
    // Total appears in the section header.
    expect(screen.getByText(/6 calls/)).toBeInTheDocument();
  });

  it("sizes bars proportionally to count / max(count)", async () => {
    const { fetchFn } = mockBackend({
      is_admin: true, usage: SAMPLE_USAGE,
    });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "admin-token",
      initialEntries: ["/admin"],
    });
    await waitFor(() =>
      expect(screen.getByTestId("usage-chart")).toBeInTheDocument(),
    );
    const rows = screen.getAllByTestId("usage-row");
    const widths = rows.map((row) => {
      const rect = row.querySelector("rect")!;
      return Number(rect.getAttribute("width"));
    });
    // Counts are [3, 2, 1] → widths must be strictly descending.
    expect(widths[0]).toBeGreaterThan(widths[1]);
    expect(widths[1]).toBeGreaterThan(widths[2]);
  });

  it("re-fetches when the window selector changes", async () => {
    const { fetchFn, calls } = mockBackend({
      is_admin: true, usage: SAMPLE_USAGE,
    });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "admin-token",
      initialEntries: ["/admin"],
    });
    await waitFor(() =>
      expect(screen.getByTestId("usage-chart")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("window-7d"));
    await waitFor(() => {
      const usageCalls = calls
        .map((c) => c.url)
        .filter((u) => u.includes("/api/admin/usage"));
      // At least the initial 24h call AND a 7d-window call.
      expect(usageCalls.some((u) => u.includes("window_hours=168"))).toBe(true);
    });
  });

  it("renders the empty state when there are no rows", async () => {
    const { fetchFn } = mockBackend({
      is_admin: true,
      usage: { window_hours: 24, total: 0, rows: [] },
    });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "admin-token",
      initialEntries: ["/admin"],
    });
    await waitFor(() =>
      expect(
        screen.getByText(/No activity in this window/i),
      ).toBeInTheDocument(),
    );
    expect(screen.queryByTestId("usage-chart")).not.toBeInTheDocument();
  });
});

// ── Wave Q: latency tab ────────────────────────────────────────────

function mockBackendWithLatency(opts: {
  usage?: { window_hours: number; total: number; rows: Array<{
    user_id: string; endpoint: string; count: number;
  }> };
  latency?: { window_hours: number; rows: Array<{
    endpoint: string; count: number;
    p50_ms: number; p95_ms: number; avg_ms: number;
  }> };
} = {}) {
  const calls: Array<{ url: string }> = [];
  const fetchFn = vi.fn(async (url: string) => {
    calls.push({ url });
    if (url.endsWith("/api/whoami")) {
      return new Response(JSON.stringify({
        user_id: "admin-user", auth_disabled: false, is_admin: true,
      }), { status: 200, headers: { "content-type": "application/json" }});
    }
    if (url.endsWith("/api/products")) {
      return new Response("[]", { status: 200,
        headers: { "content-type": "application/json" }});
    }
    if (url.includes("/api/admin/usage")) {
      return new Response(JSON.stringify(opts.usage ?? {
        window_hours: 24, total: 0, rows: [],
      }), { status: 200, headers: { "content-type": "application/json" }});
    }
    if (url.includes("/api/admin/latency")) {
      return new Response(JSON.stringify(opts.latency ?? {
        window_hours: 24, rows: [],
      }), { status: 200, headers: { "content-type": "application/json" }});
    }
    return new Response("{}", { status: 200 });
  });
  return { fetchFn, calls };
}

describe("AdminUsage · latency tab", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  const LATENCY_FIXTURE = {
    window_hours: 24,
    rows: [
      { endpoint: "verify", count: 12,
        p50_ms: 80, p95_ms: 240, avg_ms: 110 },
      { endpoint: "batch_run", count: 4,
        p50_ms: 40, p95_ms: 60, avg_ms: 48 },
    ],
  };

  it("switching to the Latency tab fetches /api/admin/latency", async () => {
    const { fetchFn, calls } = mockBackendWithLatency({
      latency: LATENCY_FIXTURE,
    });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "admin-token",
      initialEntries: ["/admin"],
    });
    // Usage tab is the default; chart loads first.
    await waitFor(() =>
      expect(screen.getByTestId("admin-tabs")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId("tab-latency"));
    await waitFor(() => {
      expect(
        calls.some((c) => c.url.includes("/api/admin/latency")),
      ).toBe(true);
    });
    await waitFor(() =>
      expect(screen.getByTestId("latency-chart")).toBeInTheDocument(),
    );
  });

  it("renders one row per endpoint with p50 and p95 bars", async () => {
    const { fetchFn } = mockBackendWithLatency({
      latency: LATENCY_FIXTURE,
    });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "admin-token",
      initialEntries: ["/admin"],
    });
    fireEvent.click(await screen.findByTestId("tab-latency"));
    await waitFor(() =>
      expect(screen.getByTestId("latency-chart")).toBeInTheDocument(),
    );
    const rows = screen.getAllByTestId("latency-row");
    expect(rows).toHaveLength(2);
    // p95 bar must extend ≥ p50 bar on each row (p95 ≥ p50 by
    // definition; the chart enforces this visually).
    for (const row of rows) {
      const p50 = Number(row.querySelector(
        '[data-testid="latency-bar-p50"]',
      )!.getAttribute("width"));
      const p95 = Number(row.querySelector(
        '[data-testid="latency-bar-p95"]',
      )!.getAttribute("width"));
      expect(p95).toBeGreaterThanOrEqual(p50);
    }
  });

  it("renders the latency empty state when there are no samples", async () => {
    const { fetchFn } = mockBackendWithLatency({
      latency: { window_hours: 24, rows: [] },
    });
    vi.stubGlobal("fetch", fetchFn);
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "admin-token",
      initialEntries: ["/admin"],
    });
    fireEvent.click(await screen.findByTestId("tab-latency"));
    await waitFor(() =>
      expect(screen.getByText(
        /No latency samples in this window/i,
      )).toBeInTheDocument(),
    );
    expect(screen.queryByTestId("latency-chart")).not.toBeInTheDocument();
  });
});
