/**
 * EvidencePanel — right slide-over showing the full evidence for one
 * citation. Opens via `useUiStore.openEvidence(citation)`. Closes
 * via Esc, backdrop click, or the explicit close button.
 *
 * Focus behavior: when opened, focus moves to the close button so a
 * keyboard user can dismiss without reaching for the mouse. When
 * closed, focus returns to wherever it was (we don't try to restore
 * an explicit target — `evidenceCitation === null` simply unmounts).
 *
 * The panel does NOT lazy-fetch a "full chunk" — what's in the
 * citation object IS the evidence. The backend already includes the
 * excerpt (up to 600 chars) and the matched span; the source URL is
 * available for the rare case the user wants to read the original.
 */
import { useEffect, useRef } from "react";

import { useLanguage } from "@/i18n";
import { useUiStore } from "@/store";

export function EvidencePanel() {
  const { t } = useLanguage();
  const citation = useUiStore((s) => s.evidenceCitation);
  const close = useUiStore((s) => s.closeEvidence);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!citation) return;
    closeRef.current?.focus();
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") close();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [citation, close]);

  if (!citation) return null;

  return (
    <div
      className="fixed inset-0 z-40"
      role="dialog"
      aria-modal="true"
      aria-labelledby="evidence-title"
    >
      {/* Backdrop */}
      <button
        type="button"
        aria-label={t.common.close}
        className="absolute inset-0 bg-zinc-900/30"
        onClick={close}
        data-testid="evidence-backdrop"
      />
      {/* Slide-over */}
      <aside
        className="absolute inset-y-0 right-0 w-full sm:w-[480px] bg-white
                   border-l border-zinc-200 shadow-lg overflow-y-auto"
        data-testid="evidence-panel"
      >
        <header className="px-5 py-4 border-b border-zinc-200 flex
                          items-center justify-between sticky top-0
                          bg-white z-10">
          <h2 id="evidence-title" className="text-base font-semibold">
            {t.evidence.title}
          </h2>
          <button
            ref={closeRef}
            type="button"
            className="btn-ghost text-xs"
            onClick={close}
            data-testid="evidence-close"
          >
            {t.common.close}
          </button>
        </header>
        <div className="px-5 py-4 space-y-4">
          <section>
            <h3 className="text-xs font-medium uppercase tracking-wide
                          text-zinc-500 mb-1.5">
              {t.evidence.publication}
            </h3>
            <p className="text-sm font-mono text-zinc-800 break-all">
              {citation.publication_id}
            </p>
          </section>
          <section>
            <h3 className="text-xs font-medium uppercase tracking-wide
                          text-zinc-500 mb-1.5">
              {t.evidence.chunk}
            </h3>
            <p className="text-xs font-mono text-zinc-600 break-all">
              {citation.chunk_id}
            </p>
          </section>
          {citation.breadcrumb.length > 0 ? (
            <section>
              <h3 className="text-xs font-medium uppercase tracking-wide
                            text-zinc-500 mb-1.5">
                {t.evidence.breadcrumb}
              </h3>
              <p className="text-sm text-zinc-700">
                {citation.breadcrumb.join(" › ")}
              </p>
            </section>
          ) : null}
          <section>
            <h3 className="text-xs font-medium uppercase tracking-wide
                          text-zinc-500 mb-1.5">
              {t.verify.citationsHeader}
            </h3>
            <blockquote
              className="text-sm text-zinc-800 leading-relaxed pl-3
                         border-l-2 border-accent-300 italic"
            >
              {citation.snippet}
            </blockquote>
            {citation.char_offset_end > citation.char_offset_start ? (
              <p className="mt-2 text-xs text-zinc-500">
                {t.evidence.matchedSpan}: {citation.char_offset_start}–
                {citation.char_offset_end}
              </p>
            ) : null}
          </section>
          <section>
            <h3 className="text-xs font-medium uppercase tracking-wide
                          text-zinc-500 mb-1.5">
              {t.evidence.sourceUrl}
            </h3>
            <a
              href={citation.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-sm text-accent-700 hover:underline break-all"
            >
              {citation.source_url}
            </a>
          </section>
        </div>
      </aside>
    </div>
  );
}
