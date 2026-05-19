/**
 * VerifyMode — single requirement, single verdict, full evidence.
 *
 * Flow:
 *   1. User types/pastes a requirement.
 *   2. User picks one or more products via ProductMultiSelect.
 *   3. Click Run verify → mutation fires, loading skeleton shows.
 *   4. On success: VerdictBadge + ConfidenceBar + DC-review banner
 *      (if applicable) + per-product breakdown + citation list.
 *   5. Per-citation row opens the EvidencePanel slide-over.
 *   6. Export Markdown saves `answer_markdown` to disk.
 *
 * Results persist in `useResultsStore.verify` so navigating away
 * (e.g. to check the diagnostics panel) and coming back keeps the
 * last verdict on screen.
 */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";

import { ProductMultiSelect } from "@/components/ProductMultiSelect";
import {
  ConfidenceBar, EmptyState, ErrorState, LoadingSkeleton,
  Spinner, VerdictBadge,
} from "@/components/primitives";
import { api } from "@/api/client";
import type { Citation, Language, VerifyResponse } from "@/api/types";
import { useLanguage } from "@/i18n";
import { useResultsStore, useUiStore } from "@/store";

export function VerifyMode() {
  const { t, lang } = useLanguage();
  const result = useResultsStore((s) => s.verify);
  const setVerify = useResultsStore((s) => s.setVerify);
  const openEvidence = useUiStore((s) => s.openEvidence);

  const [text, setText] = useState(result?.input_text ?? "");
  const [scope, setScope] = useState<string[]>(result?.product_scope ?? []);
  const [submitAttempted, setSubmitAttempted] = useState(false);

  const mutation = useMutation<VerifyResponse, Error, void>({
    mutationFn: () =>
      api.verify({
        input_text: text.trim(),
        language: (lang ?? "en") as Language,
        product_scope: scope,
      }),
    onSuccess: (r) => setVerify(r),
  });

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSubmitAttempted(true);
    if (text.trim().length < 3 || scope.length === 0) return;
    mutation.mutate();
  }

  function exportMarkdown() {
    if (!result) return;
    const blob = new Blob([result.answer_markdown], {
      type: "text/markdown;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `verify_${result.run_id}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-xl font-semibold">{t.verify.title}</h1>
        <p className="text-sm text-zinc-600 mt-1 max-w-3xl">
          {t.verify.description}
        </p>
      </header>

      {/* Form */}
      <form
        onSubmit={onSubmit}
        className="card p-4 space-y-4"
        data-testid="verify-form"
        noValidate
      >
        <div>
          <label className="label label-required" htmlFor="verify-text">
            {t.fields.requirementText}
          </label>
          <textarea
            id="verify-text"
            className="textarea"
            placeholder={t.fields.requirementTextPlaceholder}
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={4}
            data-testid="verify-textarea"
          />
        </div>
        <ProductMultiSelect
          value={scope}
          onChange={setScope}
          showError={submitAttempted}
        />
        <div className="flex justify-end">
          <button
            type="submit"
            className="btn-primary"
            disabled={mutation.isPending}
            data-testid="verify-submit"
          >
            {mutation.isPending ? <Spinner /> : null}
            {t.verify.submitButton}
          </button>
        </div>
      </form>

      {/* Results area: loading → error → result → empty */}
      {mutation.isPending ? (
        <LoadingSkeleton rows={6} />
      ) : mutation.isError ? (
        <ErrorState
          title={t.errors.invalidInput}
          detail={mutation.error.message}
          retry={() => mutation.mutate()}
        />
      ) : result ? (
        <VerifyResultView
          result={result}
          onOpenEvidence={openEvidence}
          onExport={exportMarkdown}
        />
      ) : (
        <EmptyState
          title={t.verify.emptyTitle}
          hint={t.verify.emptyHint}
        />
      )}
    </div>
  );
}

function VerifyResultView({
  result, onOpenEvidence, onExport,
}: {
  result: VerifyResponse;
  onOpenEvidence: (c: Citation) => void;
  onExport: () => void;
}) {
  const { t } = useLanguage();
  return (
    <div className="space-y-4" data-testid="verify-result">
      {result.requires_dc_review ? (
        <div role="alert" className="banner-warning rounded">
          {t.verify.dcReviewBanner}
        </div>
      ) : null}

      <section className="card">
        <header className="card-header gap-4 flex-wrap">
          <div className="flex items-center gap-3">
            <VerdictBadge kind={result.overall_support_kind} />
            <div className="text-sm">
              <span className="text-zinc-500">
                {t.common.confidence}:
              </span>
            </div>
            <ConfidenceBar value={result.overall_confidence} />
          </div>
          <button
            type="button"
            className="btn-secondary"
            onClick={onExport}
            data-testid="verify-export-md"
          >
            {t.common.exportMarkdown}
          </button>
        </header>
        <div className="card-body">
          <h3 className="text-xs font-medium uppercase tracking-wide
                        text-zinc-500 mb-2">
            {t.verify.answerHeader}
          </h3>
          <p className="text-sm whitespace-pre-wrap leading-relaxed">
            {result.answer_text}
          </p>
        </div>
      </section>

      <section className="card">
        <header className="card-header">
          <h3 className="text-sm font-semibold">
            {t.verify.perProductHeader}
          </h3>
        </header>
        <table className="data-table">
          <thead>
            <tr>
              <th>{t.common.product}</th>
              <th style={{ width: "140px" }}>{t.common.verdict}</th>
              <th style={{ width: "140px" }}>{t.common.confidence}</th>
              <th style={{ width: "100px" }}>{t.common.citations}</th>
            </tr>
          </thead>
          <tbody>
            {result.per_product.map((p) => (
              <tr key={p.product_id}>
                <td className="font-mono text-xs">{p.product_id}</td>
                <td><VerdictBadge kind={p.support_kind} /></td>
                <td><ConfidenceBar value={p.confidence} /></td>
                <td className="text-xs tabular-nums">{p.citation_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <header className="card-header">
          <h3 className="text-sm font-semibold">
            {t.verify.citationsHeader}
            <span className="ml-2 text-xs font-normal text-zinc-500">
              {result.citations.length}
            </span>
          </h3>
        </header>
        {result.citations.length === 0 ? (
          <p className="px-4 py-6 text-sm text-zinc-500">
            {t.verify.noCitations}
          </p>
        ) : (
          <ul className="divide-y divide-zinc-100">
            {result.citations.map((c) => (
              <li
                key={c.citation_id}
                className="px-4 py-3 flex items-start gap-4 hover:bg-zinc-50"
              >
                <div className="flex-1 min-w-0">
                  <p className="text-xs font-mono text-zinc-500 truncate">
                    {c.publication_id}
                  </p>
                  <p className="text-sm text-zinc-800 mt-1
                                leading-snug line-clamp-2">
                    {c.snippet}
                  </p>
                </div>
                <button
                  type="button"
                  className="btn-ghost text-xs"
                  onClick={() => onOpenEvidence(c)}
                  data-testid={`citation-open-${c.citation_id}`}
                >
                  {t.batch.rowActionEvidence}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
