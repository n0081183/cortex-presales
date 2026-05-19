/**
 * SyncLogPanel — bottom-collapsible panel for sync activity.
 *
 * The verify pipeline depends on whichever bundle is currently
 * active. This panel keeps the operator informed:
 *   * Which bundle is active (and when it was switched).
 *   * Recent sync runs (succeeded / failed / running) with their
 *     ages — so a failed indexer run is visible without leaving
 *     the verify mode they're working in.
 *
 * Polls /sync/status every 5 s while open; collapsed → no polling.
 * That's enough to catch a "just-finished" run without hammering
 * the API.
 */
import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";
import { useLanguage } from "@/i18n";
import { useUiStore } from "@/store";

import { Spinner } from "./primitives";

function timeAgo(iso: string | null): string {
  if (!iso) return "—";
  const ms = Date.now() - new Date(iso).getTime();
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

function stateBadge(status: string, t: any): { label: string; cls: string } {
  switch (status) {
    case "succeeded":
      return { label: t.syncLog.state.succeeded, cls: "badge-native" };
    case "failed":
      return { label: t.syncLog.state.failed, cls: "badge-unsupported" };
    case "running":
      return { label: t.syncLog.state.running, cls: "badge-addon" };
    case "skipped":
      return { label: t.syncLog.state.skipped, cls: "badge-inconclusive" };
    default:
      return { label: status, cls: "badge-inconclusive" };
  }
}

export function SyncLogPanel() {
  const { t } = useLanguage();
  const syncLogOpen = useUiStore((s) => s.syncLogOpen);
  const setSyncLogOpen = useUiStore((s) => s.setSyncLogOpen);

  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ["sync-status"],
    queryFn: api.syncStatus,
    refetchInterval: syncLogOpen ? 5000 : false,
    enabled: syncLogOpen,
  });

  if (!syncLogOpen) return null;

  return (
    <section
      aria-labelledby="sync-log-title"
      className="fixed bottom-0 left-0 right-0 z-30 bg-white
                 border-t border-zinc-200 shadow-lg max-h-[40vh]
                 flex flex-col"
      data-testid="sync-log-panel"
    >
      <header className="px-4 py-2 border-b border-zinc-200 flex
                        items-center justify-between bg-zinc-50">
        <h2 id="sync-log-title" className="text-sm font-medium flex items-center gap-2">
          {t.syncLog.title}
          {isFetching ? <Spinner size={10} /> : null}
        </h2>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="btn-ghost text-xs"
            onClick={() => refetch()}
          >
            {t.syncLog.refresh}
          </button>
          <button
            type="button"
            className="btn-ghost text-xs"
            onClick={() => setSyncLogOpen(false)}
          >
            {t.common.close}
          </button>
        </div>
      </header>
      <div className="px-4 py-3 overflow-y-auto flex-1">
        {isLoading ? (
          <div className="text-xs text-zinc-500">
            {t.common.loading}
          </div>
        ) : isError || !data ? (
          <div className="text-xs text-red-700">
            {t.errors.network}
          </div>
        ) : (
          <>
            <div className="text-xs">
              <span className="text-zinc-500">
                {t.syncLog.activeBundle}:
              </span>{" "}
              {data.active ? (
                <span className="font-mono text-zinc-800">
                  {data.active.bundle_id}
                </span>
              ) : (
                <span className="text-zinc-400">{t.syncLog.none}</span>
              )}
            </div>
            <h3 className="text-xs font-medium uppercase tracking-wide
                          text-zinc-500 mt-3 mb-1.5">
              {t.syncLog.recentRuns}
            </h3>
            {data.recent_runs.length === 0 ? (
              <p className="text-xs text-zinc-400">{t.syncLog.runsEmpty}</p>
            ) : (
              <ul className="space-y-1">
                {data.recent_runs.slice(0, 8).map((run) => {
                  const b = stateBadge(run.status, t);
                  return (
                    <li
                      key={run.run_id}
                      className="flex items-center gap-3 text-xs"
                    >
                      <span className={b.cls + " w-24 justify-center"}>
                        {b.label}
                      </span>
                      <span className="font-mono text-zinc-600 flex-1 truncate">
                        {run.action}
                        {run.source_id ? ` · ${run.source_id}` : ""}
                      </span>
                      <span className="text-zinc-500 tabular-nums">
                        {timeAgo(run.finished_at ?? run.started_at)}
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        )}
      </div>
    </section>
  );
}
