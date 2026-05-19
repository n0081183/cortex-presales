/**
 * GenerateMode — produce a draft answer for a requirement.
 *
 * The user supplies the same input as Verify (text + product scope)
 * but instead of a verdict they get a paragraph of text grounded in
 * the same evidence the verify pipeline would have used. Internally
 * the backend runs VERIFY first, then formats the result through
 * the generate engine — so the draft never claims a capability the
 * evidence doesn't support.
 *
 * After generation, an explicit "Run verify on this draft" action
 * sends the draft back through Verify for the audit-trail step.
 * Even though the draft is grounded, sending a customer the draft
 * without a Verify pass is discouraged — hence the secondary button
 * and a small DC-review banner when the draft hits the threshold.
 */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { ProductMultiSelect } from "@/components/ProductMultiSelect";
import {
  EmptyState, ErrorState, LoadingSkeleton, Spinner,
} from "@/components/primitives";
import { api } from "@/api/client";
import type { GenerateResponse, Language } from "@/api/types";
import { useLanguage } from "@/i18n";
import { useResultsStore } from "@/store";

export function GenerateMode() {
  const { t, lang } = useLanguage();
  const navigate = useNavigate();
  const result = useResultsStore((s) => s.generate);
  const setGenerate = useResultsStore((s) => s.setGenerate);
  const setVerify = useResultsStore((s) => s.setVerify);

  const [text, setText] = useState(result?.input_text ?? "");
  const [scope, setScope] = useState<string[]>(result?.product_scope ?? []);
  const [submitAttempted, setSubmitAttempted] = useState(false);

  const mutation = useMutation<GenerateResponse, Error, void>({
    mutationFn: () =>
      api.generate({
        input_text: text.trim(),
        language: (lang ?? "en") as Language,
        product_scope: scope,
      }),
    onSuccess: (r) => setGenerate(r),
  });

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSubmitAttempted(true);
    if (text.trim().length < 3 || scope.length === 0) return;
    mutation.mutate();
  }

  function runVerifyOnDraft() {
    if (!result) return;
    // Prefill the verify mode with the draft text + same scope.
    // Clear any previous verify result so the user sees a clean
    // loading state when they get there.
    setVerify(null);
    navigate("/verify", {
      state: { prefill: { text: result.draft_text, scope: result.product_scope } },
    });
  }

  function exportMarkdown() {
    if (!result) return;
    const blob = new Blob([result.draft_markdown], {
      type: "text/markdown;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `draft_${result.draft_id}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-xl font-semibold">{t.generate.title}</h1>
        <p className="text-sm text-zinc-600 mt-1 max-w-3xl">
          {t.generate.description}
        </p>
      </header>

      <form
        onSubmit={onSubmit}
        className="card p-4 space-y-4"
        data-testid="generate-form"
        noValidate
      >
        <div>
          <label className="label label-required" htmlFor="generate-text">
            {t.fields.requirementText}
          </label>
          <textarea
            id="generate-text"
            className="textarea"
            placeholder={t.fields.requirementTextPlaceholder}
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={4}
            data-testid="generate-textarea"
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
            data-testid="generate-submit"
          >
            {mutation.isPending ? <Spinner /> : null}
            {t.generate.submitButton}
          </button>
        </div>
      </form>

      {mutation.isPending ? (
        <LoadingSkeleton rows={5} />
      ) : mutation.isError ? (
        <ErrorState
          title={t.errors.invalidInput}
          detail={mutation.error.message}
          retry={() => mutation.mutate()}
        />
      ) : result ? (
        <section className="card" data-testid="generate-result">
          <header className="card-header">
            <h3 className="text-sm font-semibold">
              {t.generate.draftHeader}
            </h3>
            <div className="flex items-center gap-2">
              <button
                type="button"
                className="btn-secondary text-xs"
                onClick={exportMarkdown}
              >
                {t.common.exportMarkdown}
              </button>
              <button
                type="button"
                className="btn-primary text-xs"
                onClick={runVerifyOnDraft}
              >
                {t.generate.runVerifyOnDraft}
              </button>
            </div>
          </header>
          {result.requires_dc_review ? (
            <div className="px-4 pt-3">
              <div role="alert" className="banner-warning rounded">
                {t.verify.dcReviewBanner}
              </div>
            </div>
          ) : null}
          <div className="card-body">
            <p className="text-sm whitespace-pre-wrap leading-relaxed">
              {result.draft_text}
            </p>
          </div>
        </section>
      ) : (
        <EmptyState
          title={t.generate.emptyTitle}
          hint={t.generate.emptyHint}
        />
      )}
    </div>
  );
}
