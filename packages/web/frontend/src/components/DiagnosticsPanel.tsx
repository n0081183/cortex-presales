/**
 * DiagnosticsPanel — right slide-over for power-user info.
 *
 * Shows:
 *   * Versions of the IR, chunker, rules, ontology, aliases. This
 *     matters for replay/debugging: if a verdict looks odd, the
 *     first question is "what versions ran?".
 *   * Active bundle's live memory estimate (Wave L addition).
 *   * Calibration health for the last 24 hours: how many decisive
 *     verdicts, how many inconclusive, average confidence on
 *     decisive ones. Lets the operator spot a regression.
 *   * Count of products available in the ontology.
 *
 * This is read-only — no action buttons. The CLI is the place for
 * operational actions (sync, switch, gc).
 */
import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";
import { useLanguage } from "@/i18n";
import { useUiStore } from "@/store";

import { LoadingSkeleton, Spinner } from "./primitives";

function fmtBytes(n: number | undefined): string {
  if (n === undefined) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MiB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GiB`;
}

export function DiagnosticsPanel() {
  const { t } = useLanguage();
  const open = useUiStore((s) => s.diagnosticsOpen);
  const setOpen = useUiStore((s) => s.setDiagnosticsOpen);
  const closeRef = useRef<HTMLButtonElement>(null);

  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ["diagnostics"],
    queryFn: api.diagnostics,
    enabled: open,
    refetchInterval: open ? 10_000 : false,
  });

  useEffect(() => {
    if (!open) return;
    closeRef.current?.focus();
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, setOpen]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-40"
      role="dialog"
      aria-modal="true"
      aria-labelledby="diag-title"
    >
      <button
        type="button"
        aria-label={t.common.close}
        className="absolute inset-0 bg-zinc-900/30"
        onClick={() => setOpen(false)}
      />
      <aside
        className="absolute inset-y-0 right-0 w-full sm:w-[480px] bg-white
                   border-l border-zinc-200 shadow-lg overflow-y-auto"
        data-testid="diagnostics-panel"
      >
        <header className="px-5 py-4 border-b border-zinc-200 flex
                          items-center justify-between sticky top-0
                          bg-white z-10">
          <h2 id="diag-title" className="text-base font-semibold
                                         flex items-center gap-2">
            {t.diagnostics.title}
            {isFetching ? <Spinner size={10} /> : null}
          </h2>
          <button
            ref={closeRef}
            type="button"
            className="btn-ghost text-xs"
            onClick={() => setOpen(false)}
          >
            {t.common.close}
          </button>
        </header>
        <div className="px-5 py-4 space-y-5">
          {isLoading ? (
            <LoadingSkeleton rows={5} />
          ) : isError || !data ? (
            <p className="text-sm text-red-700">{t.errors.network}</p>
          ) : (
            <>
              <Section title={t.diagnostics.versions}>
                <KV label="ir_version" value={data.versions.ir_version} />
                <KV label="chunker_version" value={data.versions.chunker_version} />
                <KV label="rules_version" value={data.versions.rules_version} />
                <KV label="ontology_version" value={data.versions.ontology_version} />
                <KV label="aliases_version" value={data.versions.aliases_version} />
              </Section>

              <Section title={t.diagnostics.bundleMemory}>
                {data.active_bundle_memory ? (
                  <>
                    <KV
                      label="bundle_id"
                      value={data.active_bundle_memory.bundle_id ?? "—"}
                      mono
                    />
                    <KV
                      label={t.diagnostics.chunksBytes}
                      value={fmtBytes(data.active_bundle_memory.chunks_bytes)}
                    />
                    <KV
                      label={t.diagnostics.postingsBytes}
                      value={fmtBytes(data.active_bundle_memory.postings_bytes)}
                    />
                    <KV
                      label={t.diagnostics.totalBytes}
                      value={fmtBytes(data.active_bundle_memory.total_bytes)}
                    />
                  </>
                ) : (
                  <p className="text-xs text-zinc-500">
                    {t.diagnostics.notLoaded}
                  </p>
                )}
              </Section>

              <Section title={t.diagnostics.calibrationHealth}>
                <KV
                  label={t.diagnostics.decisiveCount}
                  value={data.calibration_health.decisive_count}
                />
                <KV
                  label={t.diagnostics.indecisiveCount}
                  value={data.calibration_health.indecisive_count}
                />
                <KV
                  label={t.diagnostics.avgConfidenceDecisive}
                  value={
                    data.calibration_health.avg_confidence_decisive.toFixed(3)
                  }
                />
              </Section>

              <Section
                title={`${t.diagnostics.productsAvailable} (${data.products_available.length})`}
              >
                <ul className="text-xs text-zinc-700 space-y-0.5">
                  {data.products_available.map((p) => (
                    <li
                      key={p.product_id}
                      className="flex justify-between gap-2"
                    >
                      <span className="font-mono">{p.product_id}</span>
                      <span className="text-zinc-500 truncate">
                        {p.display_name}
                      </span>
                    </li>
                  ))}
                </ul>
              </Section>

              <div className="pt-2 border-t border-zinc-100">
                <button
                  type="button"
                  className="btn-ghost text-xs w-full"
                  onClick={() => refetch()}
                >
                  {t.syncLog.refresh}
                </button>
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  );
}

function Section({
  title, children,
}: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="text-xs font-medium uppercase tracking-wide
                    text-zinc-500 mb-2">
        {title}
      </h3>
      <div className="space-y-1">{children}</div>
    </section>
  );
}

function KV({
  label, value, mono = false,
}: { label: string; value: React.ReactNode; mono?: boolean }) {
  return (
    <div className="flex justify-between gap-3 text-xs">
      <span className="text-zinc-500">{label}</span>
      <span
        className={
          "text-zinc-800 tabular-nums " + (mono ? "font-mono break-all" : "")
        }
      >
        {value}
      </span>
    </div>
  );
}
