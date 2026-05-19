/**
 * BatchMode — multi-step page for batch verifying an RFP.
 *
 * Step 1: Upload (FileUpload → /api/intake/upload).
 * Step 2: Review extracted requirements (RequirementPreview).
 *         User edits text inline, toggles per-row exclusion.
 * Step 3: Default product scope + Run batch button.
 * Step 4: Progress + ResultsTable. Results stream in as the
 *         background worker completes each row. The table renders
 *         progressively so the user sees rows appearing.
 *
 * Polls /api/batch/{id} every 500 ms while running, stops as soon
 * as state ∈ {completed, failed}. The store keeps the result on
 * file across mode navigations, and the export is generated from
 * the durable backend record — so "I exported, can I close this
 * tab?" is always yes.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation } from "@tanstack/react-query";

import { FileUpload } from "@/components/FileUpload";
import { ProductMultiSelect } from "@/components/ProductMultiSelect";
import { ProgressBar } from "@/components/ProgressBar";
import { RequirementPreview } from "@/components/RequirementPreview";
import { ResultsTable } from "@/components/ResultsTable";
import {
  EmptyState, ErrorState, LoadingSkeleton, Spinner, SuccessNote,
} from "@/components/primitives";
import { api } from "@/api/client";
import type {
  BatchStartResponse, Citation, IntakeRequirement,
  IntakeResponse, Language,
} from "@/api/types";
import { fmt, useLanguage } from "@/i18n";
import { useResultsStore, useUiStore } from "@/store";

type Stage = "upload" | "review" | "running" | "done";

export function BatchMode() {
  const { t, lang } = useLanguage();
  const intake = useResultsStore((s) => s.intake);
  const setIntake = useResultsStore((s) => s.setIntake);
  const batch = useResultsStore((s) => s.batch);
  const setBatch = useResultsStore((s) => s.setBatch);
  const markBatchExported = useResultsStore((s) => s.markBatchExported);
  const openEvidence = useUiStore((s) => s.openEvidence);

  const [edited, setEdited] = useState<IntakeRequirement[]>(
    intake?.requirements ?? [],
  );
  useEffect(() => {
    setEdited(intake?.requirements ?? []);
  }, [intake]);

  const [defaultScope, setDefaultScope] = useState<string[]>([]);
  const [submitAttempted, setSubmitAttempted] = useState(false);
  const [activeBatchId, setActiveBatchId] = useState<string | null>(
    batch?.progress.batch_id ?? null,
  );

  // Upload mutation
  const upload = useMutation<IntakeResponse, Error, File>({
    mutationFn: (file) =>
      api.intakeUpload(file, (lang ?? "en") as Language),
    onSuccess: (r) => setIntake(r),
  });

  // Run-batch mutation
  const start = useMutation<BatchStartResponse, Error, void>({
    mutationFn: () => {
      if (!intake) throw new Error("no intake");
      return api.batchRun({
        intake_id: intake.intake_id,
        language: (lang ?? "en") as Language,
        default_product_scope: defaultScope,
        requirements: edited,
      });
    },
    onSuccess: (r) => setActiveBatchId(r.batch_id),
  });

  // Live progress via Server-Sent Events. We hold the accumulating
  // BatchProgress in component state and update it as events stream
  // in. SSE replaces the 500ms refetch loop from Wave M; the
  // polling endpoint still exists (it stays the OpenAPI-discoverable
  // path for non-SSE clients), but the UI uses the stream.
  const [liveProgress, setLiveProgress] = useState<
    import("@/api/types").BatchProgress | null
  >(null);

  useEffect(() => {
    if (!activeBatchId) {
      setLiveProgress(null);
      return;
    }
    const ctrl = new AbortController();
    (async () => {
      const seedRows: import("@/api/types").BatchResultRow[] = [];
      let state: import("@/api/types").BatchState = "queued";
      let completed = 0;
      let total = 0;
      const flush = () => {
        const snapshot: import("@/api/types").BatchProgress = {
          batch_id: activeBatchId,
          state, total, completed, failed: 0,
          started_at: null, finished_at: null, error_msg: null,
          results: [...seedRows],
        };
        setLiveProgress(snapshot);
        setBatch(snapshot);
      };
      try {
        const url = `/api/batch/${activeBatchId}/stream`;
        for await (const evt of (await import("@/api/sse")).streamSSE(
          url, { signal: ctrl.signal },
        )) {
          if (evt.event === "state") {
            state = JSON.parse(evt.data).state;
            flush();
          } else if (evt.event === "progress") {
            const p = JSON.parse(evt.data);
            completed = p.completed; total = p.total;
            flush();
          } else if (evt.event === "row") {
            const row = JSON.parse(evt.data) as
              import("@/api/types").BatchResultRow;
            // De-dupe by requirement_id in case of retries.
            const idx = seedRows.findIndex(
              (r) => r.requirement_id === row.requirement_id,
            );
            if (idx >= 0) seedRows[idx] = row;
            else seedRows.push(row);
            flush();
          } else if (evt.event === "done") {
            break;
          }
        }
      } catch (e) {
        if ((e as { name?: string }).name === "AbortError") return;
        // Network or 401 — surface via the store as a failed state.
        setLiveProgress((prev) =>
          prev ? { ...prev, state: "failed",
                   error_msg: (e as Error).message ?? "stream error" }
               : null,
        );
      }
    })();
    return () => ctrl.abort();
  }, [activeBatchId, setBatch]);

  const stage: Stage = useMemo(() => {
    if (!intake) return "upload";
    if (!activeBatchId) return "review";
    if (liveProgress?.state === "completed"
        || liveProgress?.state === "failed") {
      return "done";
    }
    return "running";
  }, [intake, activeBatchId, liveProgress]);

  function startBatch() {
    setSubmitAttempted(true);
    if (defaultScope.length === 0) return;
    start.mutate();
  }

  async function onExport() {
    if (!activeBatchId) return;
    const md = await api.batchExport(activeBatchId);
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${activeBatchId}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    markBatchExported();
  }

  function resetForNewBatch() {
    setIntake(null);
    setBatch(null);
    setActiveBatchId(null);
    setEdited([]);
    setDefaultScope([]);
    setSubmitAttempted(false);
  }

  const queuedCount = edited.filter((r) => !r.is_excluded).length;
  const excludedCount = edited.length - queuedCount;

  return (
    <div className="space-y-6">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">{t.batch.title}</h1>
          <p className="text-sm text-zinc-600 mt-1 max-w-3xl">
            {t.batch.description}
          </p>
        </div>
        {stage !== "upload" ? (
          <button
            type="button"
            className="btn-secondary text-xs"
            onClick={resetForNewBatch}
            data-testid="batch-reset"
          >
            {t.common.cancel}
          </button>
        ) : null}
      </header>

      <Stepper stage={stage} />

      {/* Stage 1: upload */}
      {stage === "upload" ? (
        <section className="card p-4 space-y-3">
          <h2 className="text-sm font-semibold">{t.fields.upload}</h2>
          <p className="text-xs text-zinc-500">
            {t.fields.uploadHelp}
          </p>
          <FileUpload
            onFile={(f) => upload.mutate(f)}
            disabled={upload.isPending}
          />
          {upload.isPending ? (
            <p className="text-xs text-zinc-500 flex items-center gap-2">
              <Spinner size={12} /> {t.common.loading}
            </p>
          ) : null}
          {upload.isError ? (
            <ErrorState
              title={t.errors.parseFailed}
              detail={upload.error.message}
            />
          ) : null}
        </section>
      ) : null}

      {/* Stage 2: review */}
      {stage === "review" && intake ? (
        <div className="space-y-4">
          <RequirementPreview
            intakeId={intake.intake_id}
            filename={intake.source_filename}
            requirements={edited}
            onChange={setEdited}
          />
          <section className="card p-4 space-y-4">
            <ProductMultiSelect
              value={defaultScope}
              onChange={setDefaultScope}
              showError={submitAttempted}
            />
            <p className="text-xs text-zinc-500">
              {fmt(t.batch.queuedCount, { n: queuedCount, x: excludedCount })}
            </p>
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                className="btn-primary"
                onClick={startBatch}
                disabled={start.isPending || queuedCount === 0}
                data-testid="batch-run-submit"
              >
                {start.isPending ? <Spinner /> : null}
                {t.common.runBatch}
              </button>
            </div>
            {start.isError ? (
              <ErrorState
                title={t.errors.batchFailed}
                detail={start.error.message}
              />
            ) : null}
          </section>
        </div>
      ) : null}

      {/* Stage 3: running */}
      {stage === "running" && liveProgress ? (
        <section className="card p-4 space-y-3" data-testid="batch-running">
          <p className="text-sm font-medium text-zinc-800">
            {fmt(t.batch.runningBatch, {
              done: liveProgress.completed,
              total: liveProgress.total,
            })}
          </p>
          <ProgressBar
            done={liveProgress.completed}
            total={liveProgress.total}
            label={t.batch.runningBatch}
          />
          {/* Streamed table — rows appear as the worker completes them */}
          {liveProgress.results.length > 0 ? (
            <ResultsTable
              rows={liveProgress.results}
              onOpenEvidence={(_id, c: Citation) => openEvidence(c)}
            />
          ) : (
            <LoadingSkeleton rows={3} className="mt-4" />
          )}
        </section>
      ) : null}

      {/* Stage 4: done */}
      {stage === "done" && liveProgress ? (
        <div className="space-y-4">
          {liveProgress.state === "failed" ? (
            <ErrorState
              title={t.errors.batchFailed}
              detail={liveProgress.error_msg || ""}
            />
          ) : (
            <SuccessNote>
              <div className="flex items-center justify-between gap-3">
                <p>
                  {t.batch.completed}: {liveProgress.completed} /{" "}
                  {liveProgress.total}
                </p>
                <div className="flex items-center gap-2">
                  {batch?.exportedAt ? (
                    <span className="text-xs text-emerald-700">
                      {t.common.exportMarkdown}: ✓
                    </span>
                  ) : null}
                  <button
                    type="button"
                    className="btn-secondary text-xs"
                    onClick={onExport}
                    data-testid="batch-export-md"
                  >
                    {t.common.exportMarkdown}
                  </button>
                </div>
              </div>
              <p className="text-xs mt-1 text-emerald-800/80">
                {t.batch.exportPersistedHint}
              </p>
            </SuccessNote>
          )}
          <ResultsTable
            rows={liveProgress.results}
            onOpenEvidence={(_id, c: Citation) => openEvidence(c)}
          />
        </div>
      ) : null}

      {/* Initial empty state */}
      {stage === "upload" && !upload.isPending && !upload.isError ? (
        <EmptyState
          title={t.batch.emptyTitle}
          hint={t.batch.emptyHint}
        />
      ) : null}
    </div>
  );
}

function Stepper({ stage }: { stage: Stage }) {
  const { t } = useLanguage();
  const steps = [
    { key: "upload", label: t.batch.uploadStep },
    { key: "review", label: t.batch.reviewStep },
    { key: "running", label: t.batch.runStep },
    { key: "done", label: t.batch.resultsStep },
  ] as const;
  const idx = steps.findIndex((s) => s.key === stage);
  return (
    <ol className="flex items-center gap-2 text-xs" data-testid="batch-stepper">
      {steps.map((s, i) => {
        const done = i < idx;
        const active = i === idx;
        return (
          <li key={s.key} className="flex items-center gap-2">
            <span
              className={
                "inline-flex items-center justify-center w-5 h-5 rounded-full " +
                "border text-[10px] tabular-nums " +
                (done
                  ? "bg-accent-700 text-white border-accent-700"
                  : active
                    ? "bg-white text-accent-700 border-accent-700"
                    : "bg-white text-zinc-400 border-zinc-300")
              }
            >
              {i + 1}
            </span>
            <span
              className={
                (active || done) ? "text-zinc-800 font-medium" : "text-zinc-500"
              }
            >
              {s.label}
            </span>
            {i < steps.length - 1 ? (
              <span className="text-zinc-300">›</span>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}
