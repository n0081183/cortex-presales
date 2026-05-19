/**
 * AdminUsage — admin dashboard with two tabs:
 *   * "By user" — per-user, per-endpoint call counts (Wave P).
 *   * "Latency" — per-endpoint p50/p95 histogram (Wave Q).
 *
 * Both views share the lookback-window selector at the top and use
 * the same inline-SVG horizontal bar chart styling. Tab state lives
 * in component state so switching is instant (no URL churn).
 *
 * Only reachable when ``whoami.is_admin === true``; the Layout
 * hides the link for non-admins and the backend returns 403 if a
 * non-admin guesses the URL.
 *
 * Custom SVG (no recharts) keeps the design tokens consistent and
 * the bundle small. The latency view draws each endpoint as a row
 * with two stacked bars: p50 (zinc) and p95 (accent overlay). The
 * count appears at the far right.
 */
import { useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";

import {
  EmptyState, ErrorState, LoadingSkeleton,
} from "@/components/primitives";
import { api } from "@/api/client";
import type { LatencyResponse, UsageResponse } from "@/api/types";

type Tab = "usage" | "latency";

const WINDOWS: Array<{ label: string; hours: number }> = [
  { label: "24h", hours: 24 },
  { label: "7d", hours: 7 * 24 },
  { label: "30d", hours: 30 * 24 },
  { label: "max", hours: 720 },
];

export function AdminUsage() {
  const [windowHours, setWindowHours] = useState(24);
  const [tab, setTab] = useState<Tab>("usage");

  return (
    <div className="space-y-6" data-testid="admin-usage-page">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Admin</h1>
          <p className="text-sm text-zinc-600 mt-1 max-w-2xl">
            Usage and latency, grouped by user and endpoint. Pulled
            from the audit log (see Waves N + Q).
          </p>
        </div>
        <div
          className="text-xs border border-zinc-200 rounded
                     overflow-hidden flex"
          role="group"
          aria-label="Lookback window"
          data-testid="window-selector"
        >
          {WINDOWS.map((w) => (
            <button
              key={w.hours}
              type="button"
              onClick={() => setWindowHours(w.hours)}
              className={
                "px-2.5 py-1 font-medium " +
                (windowHours === w.hours
                  ? "bg-zinc-100 text-zinc-900"
                  : "text-zinc-500 hover:text-zinc-900")
              }
              data-testid={`window-${w.label}`}
              aria-pressed={windowHours === w.hours}
            >
              {w.label}
            </button>
          ))}
        </div>
      </header>

      <div
        role="tablist"
        aria-label="Admin views"
        className="border-b border-zinc-200 flex gap-1"
        data-testid="admin-tabs"
      >
        <TabButton
          active={tab === "usage"}
          onClick={() => setTab("usage")}
          testId="tab-usage"
        >
          By user
        </TabButton>
        <TabButton
          active={tab === "latency"}
          onClick={() => setTab("latency")}
          testId="tab-latency"
        >
          Latency
        </TabButton>
      </div>

      {tab === "usage" ? (
        <UsageView windowHours={windowHours} />
      ) : (
        <LatencyView windowHours={windowHours} />
      )}
    </div>
  );
}

function TabButton({
  active, onClick, testId, children,
}: {
  active: boolean; onClick: () => void; testId: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      onClick={onClick}
      data-testid={testId}
      className={
        "px-3 h-9 -mb-px text-sm font-medium border-b-2 transition-colors " +
        (active
          ? "border-accent-700 text-zinc-900"
          : "border-transparent text-zinc-500 hover:text-zinc-900")
      }
    >
      {children}
    </button>
  );
}

// ── Usage view (Wave P, preserved) ─────────────────────────────────

function UsageView({ windowHours }: { windowHours: number }) {
  const query = useQuery({
    queryKey: ["admin-usage", windowHours],
    queryFn: () => api.usage(windowHours),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });

  if (query.isError) {
    return (
      <ErrorState
        title="Could not load usage"
        detail={query.error.message}
        retry={() => query.refetch()}
      />
    );
  }
  if (query.isLoading && !query.data) {
    return <LoadingSkeleton rows={6} />;
  }
  if (!query.data || query.data.rows.length === 0) {
    return (
      <EmptyState
        title="No activity in this window"
        hint="No /api/* calls have been recorded for the chosen window."
      />
    );
  }
  return <UsageChart data={query.data} />;
}

function UsageChart({ data }: { data: UsageResponse }) {
  const maxCount = Math.max(...data.rows.map((r) => r.count));
  const rowH = 28;
  const labelW = 240;
  const chartW = 480;
  const barW = chartW - labelW - 16;
  const height = data.rows.length * rowH;
  const ariaLabel = `${data.rows.length} rows over ${data.window_hours}h, ` +
    `total ${data.total} calls.`;

  return (
    <section className="card" aria-labelledby="usage-heading">
      <header className="card-header">
        <h2 id="usage-heading" className="text-sm font-semibold">
          By user × endpoint
          <span className="ml-2 text-xs font-normal text-zinc-500">
            {data.total} calls · last {data.window_hours}h
          </span>
        </h2>
      </header>
      <div className="card-body overflow-x-auto">
        <svg
          width={chartW}
          height={height + 8}
          viewBox={`0 0 ${chartW} ${height + 8}`}
          role="img"
          aria-label={ariaLabel}
          data-testid="usage-chart"
          className="block"
        >
          {data.rows.map((r, i) => {
            const y = i * rowH;
            const pct = maxCount === 0 ? 0 : r.count / maxCount;
            const w = Math.max(2, pct * barW);
            return (
              <g
                key={`${r.user_id}-${r.endpoint}`}
                data-testid="usage-row"
                data-user={r.user_id}
                data-endpoint={r.endpoint}
              >
                <text
                  x={labelW - 8} y={y + rowH / 2} dy="0.35em"
                  textAnchor="end"
                  className="fill-zinc-700"
                  style={{ font: "500 12px Inter, sans-serif" }}
                >
                  <tspan className="fill-zinc-900">{r.user_id}</tspan>
                  <tspan className="fill-zinc-400" dx="6">·</tspan>
                  <tspan dx="6" className="fill-zinc-600">
                    {r.endpoint}
                  </tspan>
                </text>
                <rect
                  x={labelW} y={y + 6}
                  width={w} height={rowH - 12} rx={2}
                  className="fill-accent-700"
                />
                <text
                  x={labelW + w + 6} y={y + rowH / 2} dy="0.35em"
                  className="fill-zinc-700"
                  style={{ font: "500 12px Inter, sans-serif" }}
                >
                  {r.count}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </section>
  );
}

// ── Latency view (Wave Q) ──────────────────────────────────────────

function LatencyView({ windowHours }: { windowHours: number }) {
  const query = useQuery({
    queryKey: ["admin-latency", windowHours],
    queryFn: () => api.latency(windowHours),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });

  if (query.isError) {
    return (
      <ErrorState
        title="Could not load latency"
        detail={query.error.message}
        retry={() => query.refetch()}
      />
    );
  }
  if (query.isLoading && !query.data) {
    return <LoadingSkeleton rows={6} />;
  }
  if (!query.data || query.data.rows.length === 0) {
    return (
      <EmptyState
        title="No latency samples in this window"
        hint={
          "Endpoints record duration_ms on each request; once any " +
          "/api/* call lands the histogram populates."
        }
      />
    );
  }
  return <LatencyChart data={query.data} />;
}

function LatencyChart({ data }: { data: LatencyResponse }) {
  // Scale to the largest p95 across endpoints so the chart's
  // horizontal axis is comparable row-to-row. p50 renders as a zinc
  // base bar; p95 renders as a lighter accent overlay that extends
  // past p50 to the right.
  const maxP95 = Math.max(...data.rows.map((r) => r.p95_ms), 1);
  const rowH = 32;
  const labelW = 160;
  const chartW = 520;
  const countW = 56;
  const barAreaW = chartW - labelW - countW - 16;
  const height = data.rows.length * rowH;
  const ariaLabel =
    `Latency for ${data.rows.length} endpoints over ` +
    `${data.window_hours}h.`;

  return (
    <section className="card" aria-labelledby="latency-heading">
      <header className="card-header">
        <h2 id="latency-heading" className="text-sm font-semibold">
          Endpoint latency (p50 / p95)
          <span className="ml-2 text-xs font-normal text-zinc-500">
            last {data.window_hours}h
          </span>
        </h2>
      </header>
      <div className="card-body overflow-x-auto">
        <svg
          width={chartW}
          height={height + 8}
          viewBox={`0 0 ${chartW} ${height + 8}`}
          role="img"
          aria-label={ariaLabel}
          data-testid="latency-chart"
          className="block"
        >
          {data.rows.map((r, i) => {
            const y = i * rowH;
            const p50W = Math.max(2, (r.p50_ms / maxP95) * barAreaW);
            const p95W = Math.max(p50W, (r.p95_ms / maxP95) * barAreaW);
            return (
              <g
                key={r.endpoint}
                data-testid="latency-row"
                data-endpoint={r.endpoint}
                data-p50={r.p50_ms}
                data-p95={r.p95_ms}
              >
                <text
                  x={labelW - 8} y={y + rowH / 2} dy="0.35em"
                  textAnchor="end"
                  className="fill-zinc-900"
                  style={{ font: "500 12px Inter, sans-serif" }}
                >
                  {r.endpoint}
                </text>
                {/* p95 underlay (lighter), p50 on top (darker) so
                    the eye reads p50 as "typical" and p95 as the
                    tail. */}
                <rect
                  x={labelW} y={y + 8}
                  width={p95W} height={rowH - 16} rx={2}
                  className="fill-accent-300"
                  data-testid="latency-bar-p95"
                />
                <rect
                  x={labelW} y={y + 8}
                  width={p50W} height={rowH - 16} rx={2}
                  className="fill-accent-700"
                  data-testid="latency-bar-p50"
                />
                <text
                  x={labelW + p95W + 6} y={y + rowH / 2} dy="0.35em"
                  className="fill-zinc-600"
                  style={{ font: "500 11px Inter, sans-serif" }}
                >
                  p50 {Math.round(r.p50_ms)}ms · p95 {Math.round(r.p95_ms)}ms
                </text>
                <text
                  x={chartW - 4} y={y + rowH / 2} dy="0.35em"
                  textAnchor="end"
                  className="fill-zinc-500"
                  style={{ font: "500 11px Inter, sans-serif" }}
                >
                  n={r.count}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </section>
  );
}
