/**
 * RecommendMode — exploratory mode that surfaces candidate products
 * for a given need, without an evidence-grounded verdict.
 *
 * The persistent `RecommendBanner` at the top is the contract: this
 * is NOT verification. Each candidate card shows the product, a
 * retrieval score, a hit count, and one representative snippet
 * (clickable → opens EvidencePanel with the source URL).
 *
 * No product multi-select here — that's the point: the user
 * doesn't know which product yet. Top-K is fixed at 5 server-side.
 */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";

import { RecommendBanner } from "@/components/RecommendBanner";
import {
  EmptyState, ErrorState, LoadingSkeleton, Spinner,
} from "@/components/primitives";
import { api } from "@/api/client";
import type {
  Citation, Language, RecommendResponse,
} from "@/api/types";
import { useLanguage } from "@/i18n";
import { useResultsStore, useUiStore } from "@/store";

export function RecommendMode() {
  const { t, lang } = useLanguage();
  const result = useResultsStore((s) => s.recommend);
  const setRecommend = useResultsStore((s) => s.setRecommend);
  const openEvidence = useUiStore((s) => s.openEvidence);

  const [text, setText] = useState(result?.input_text ?? "");

  const mutation = useMutation<RecommendResponse, Error, void>({
    mutationFn: () =>
      api.recommend({
        input_text: text.trim(),
        language: (lang ?? "en") as Language,
      }),
    onSuccess: (r) => setRecommend(r),
  });

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (text.trim().length < 3) return;
    mutation.mutate();
  }

  function openSnippetEvidence(c: {
    product_id: string; display_name: string; score: number;
    hit_count: number; top_snippet: string; top_chunk_id: string | null;
  }) {
    // Synthesize a Citation for the evidence panel. The recommend
    // endpoint doesn't return Citation objects (no per-product
    // verdict), so we adapt the candidate's top hit.
    const citation: Citation = {
      citation_id: `rec_${c.product_id}`,
      chunk_id: c.top_chunk_id ?? "",
      publication_id: c.product_id,
      source_url: "",
      breadcrumb: [c.display_name],
      snippet: c.top_snippet,
      matched_text: null,
      char_offset_start: 0,
      char_offset_end: 0,
    };
    openEvidence(citation);
  }

  return (
    <div className="space-y-6">
      <RecommendBanner />

      <header>
        <h1 className="text-xl font-semibold">{t.recommend.title}</h1>
        <p className="text-sm text-zinc-600 mt-1 max-w-3xl">
          {t.recommend.description}
        </p>
      </header>

      <form
        onSubmit={onSubmit}
        className="card p-4 space-y-4"
        data-testid="recommend-form"
        noValidate
      >
        <div>
          <label className="label label-required" htmlFor="rec-text">
            {t.fields.requirementText}
          </label>
          <textarea
            id="rec-text"
            className="textarea"
            placeholder={t.fields.requirementTextPlaceholder}
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            data-testid="recommend-textarea"
          />
        </div>
        <div className="flex justify-end">
          <button
            type="submit"
            className="btn-primary"
            disabled={mutation.isPending}
            data-testid="recommend-submit"
          >
            {mutation.isPending ? <Spinner /> : null}
            {t.recommend.submitButton}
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
        <section
          className="card"
          aria-labelledby="rec-candidates"
          data-testid="recommend-result"
        >
          <header className="card-header">
            <h2 id="rec-candidates" className="text-sm font-semibold">
              {t.recommend.candidatesHeader}
              <span className="ml-2 text-xs font-normal text-zinc-500">
                {result.candidates.length}
              </span>
            </h2>
          </header>
          {result.candidates.length === 0 ? (
            <p className="px-4 py-6 text-sm text-zinc-500">
              {t.common.noResults}
            </p>
          ) : (
            <ul className="divide-y divide-zinc-100">
              {result.candidates.map((c, i) => (
                <li
                  key={c.product_id}
                  className="px-4 py-3 flex items-start gap-4 hover:bg-zinc-50"
                  data-testid="recommend-candidate"
                >
                  <span
                    className="text-xs tabular-nums text-zinc-400 mt-0.5
                               w-5 text-right"
                  >
                    {i + 1}
                  </span>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-baseline gap-3">
                      <p className="text-sm font-medium text-zinc-900">
                        {c.display_name}
                      </p>
                      <span className="text-xs font-mono text-zinc-500">
                        {c.product_id}
                      </span>
                    </div>
                    <p className="text-xs text-zinc-700 mt-1 leading-snug
                                  line-clamp-2">
                      {c.top_snippet}
                    </p>
                    <div className="text-xs text-zinc-500 mt-1 flex gap-4">
                      <span>
                        {t.recommend.scoreLabel}:{" "}
                        <span className="tabular-nums text-zinc-700">
                          {c.score.toFixed(3)}
                        </span>
                      </span>
                      <span>
                        {t.recommend.hitCountLabel}:{" "}
                        <span className="tabular-nums text-zinc-700">
                          {c.hit_count}
                        </span>
                      </span>
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn-ghost text-xs"
                    onClick={() => openSnippetEvidence(c)}
                    disabled={!c.top_snippet}
                  >
                    {t.batch.rowActionEvidence}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : (
        <EmptyState
          title={t.recommend.emptyTitle}
          hint={t.recommend.emptyHint}
        />
      )}
    </div>
  );
}
