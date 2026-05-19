/**
 * ResultsTable — the batch results grid.
 *
 * Features:
 *   * Sortable by verdict, confidence, requirement text (click header).
 *   * Filterable by verdict and confidence range (toolbar above table).
 *   * Per-row "Evidence" action opens the EvidencePanel slide-over
 *     for that row's first citation (parent controls).
 *   * Sticky header so the toolbar + headers stay visible while
 *     scrolling rows.
 *
 * The component is presentational; the parent owns the data and
 * `onOpenEvidence` callback.
 */
import { useMemo, useState } from "react";

import { useLanguage } from "@/i18n";
import type {
  BatchResultRow, Citation, SupportKind,
} from "@/api/types";

import { ConfidenceBar, VerdictBadge } from "./primitives";

type SortKey = "requirement" | "verdict" | "confidence";
type SortDir = "asc" | "desc";

interface Props {
  rows: BatchResultRow[];
  onOpenEvidence: (rowId: string, citation: Citation) => void;
}

const VERDICT_OPTIONS: Array<SupportKind | "all"> = [
  "all", "native", "addon", "unsupported", "inconclusive",
];

export function ResultsTable({ rows, onOpenEvidence }: Props) {
  const { t } = useLanguage();
  const [verdictFilter, setVerdictFilter] =
    useState<SupportKind | "all">("all");
  const [minConf, setMinConf] = useState(0);
  const [sortKey, setSortKey] = useState<SortKey>("confidence");
  const [sortDir, setSortDir] = useState<SortDir>("desc");

  const filtered = useMemo(() => {
    let out = rows;
    if (verdictFilter !== "all") {
      out = out.filter((r) => r.support_kind === verdictFilter);
    }
    if (minConf > 0) {
      out = out.filter((r) => r.confidence >= minConf);
    }
    out = [...out].sort((a, b) => {
      let cmp = 0;
      if (sortKey === "confidence") {
        cmp = a.confidence - b.confidence;
      } else if (sortKey === "verdict") {
        cmp = a.support_kind.localeCompare(b.support_kind);
      } else {
        cmp = a.requirement_text.localeCompare(b.requirement_text);
      }
      return sortDir === "asc" ? cmp : -cmp;
    });
    return out;
  }, [rows, verdictFilter, minConf, sortKey, sortDir]);

  function toggleSort(key: SortKey) {
    if (sortKey === key) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir("desc");
    }
  }

  return (
    <section
      className="card"
      aria-labelledby="results-header"
      data-testid="results-table"
    >
      <header className="card-header gap-3 flex-wrap">
        <h2 id="results-header" className="text-base font-semibold">
          {t.batch.resultsStep}
          <span className="ml-2 text-xs font-normal text-zinc-500">
            {filtered.length} / {rows.length}
          </span>
        </h2>
        <div className="flex items-center gap-3">
          <label className="text-xs text-zinc-600">
            {t.batch.filterByVerdict}
            <select
              value={verdictFilter}
              onChange={(e) =>
                setVerdictFilter(e.target.value as SupportKind | "all")
              }
              className="select ml-2 inline-block w-auto py-0.5 text-xs"
              data-testid="filter-verdict"
            >
              {VERDICT_OPTIONS.map((v) => (
                <option key={v} value={v}>
                  {v === "all" ? "—" : v}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs text-zinc-600 flex items-center gap-2">
            {t.batch.filterByConfidence}
            <input
              type="range"
              min={0} max={100} step={5}
              value={Math.round(minConf * 100)}
              onChange={(e) => setMinConf(Number(e.target.value) / 100)}
              className="w-24"
              data-testid="filter-confidence"
            />
            <span className="tabular-nums text-zinc-700 min-w-[2.5rem]">
              ≥ {Math.round(minConf * 100)}%
            </span>
          </label>
        </div>
      </header>
      <div className="card-body p-0 max-h-[60vh] overflow-auto">
        <table className="data-table">
          <thead>
            <tr>
              <th
                role="button"
                onClick={() => toggleSort("requirement")}
                aria-sort={
                  sortKey === "requirement"
                    ? sortDir === "asc" ? "ascending" : "descending"
                    : "none"
                }
                data-testid="th-requirement"
              >
                {t.batch.columnRequirement}
                {sortKey === "requirement" ? (
                  <span aria-hidden="true">
                    {sortDir === "asc" ? " ▲" : " ▼"}
                  </span>
                ) : null}
              </th>
              <th style={{ width: "180px" }}>
                {t.batch.columnSection}
              </th>
              <th
                role="button"
                style={{ width: "120px" }}
                onClick={() => toggleSort("verdict")}
                aria-sort={
                  sortKey === "verdict"
                    ? sortDir === "asc" ? "ascending" : "descending"
                    : "none"
                }
                data-testid="th-verdict"
              >
                {t.batch.columnVerdict}
              </th>
              <th
                role="button"
                style={{ width: "120px" }}
                onClick={() => toggleSort("confidence")}
                aria-sort={
                  sortKey === "confidence"
                    ? sortDir === "asc" ? "ascending" : "descending"
                    : "none"
                }
                data-testid="th-confidence"
              >
                {t.batch.columnConfidence}
                {sortKey === "confidence" ? (
                  <span aria-hidden="true">
                    {sortDir === "asc" ? " ▲" : " ▼"}
                  </span>
                ) : null}
              </th>
              <th style={{ width: "80px" }}>
                {t.batch.columnDcReview}
              </th>
              <th style={{ width: "100px" }}></th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={6} className="text-center text-zinc-500 py-8">
                  {t.common.noResults}
                </td>
              </tr>
            ) : (
              filtered.map((r) => (
                <tr key={r.requirement_id} data-testid="result-row">
                  <td className="leading-snug">{r.requirement_text}</td>
                  <td className="text-xs text-zinc-500">
                    {r.section_path.join(" › ") || "—"}
                  </td>
                  <td>
                    <VerdictBadge kind={r.support_kind} />
                  </td>
                  <td>
                    <ConfidenceBar value={r.confidence} />
                  </td>
                  <td className="text-xs">
                    {r.requires_dc_review ? (
                      <span className="text-amber-700 font-medium">●</span>
                    ) : (
                      <span className="text-zinc-300">○</span>
                    )}
                  </td>
                  <td>
                    <button
                      className="btn-ghost text-xs py-0.5 px-2"
                      onClick={() =>
                        r.citations[0] &&
                        onOpenEvidence(r.requirement_id, r.citations[0])
                      }
                      disabled={r.citations.length === 0}
                      data-testid={`row-evidence-${r.requirement_id}`}
                    >
                      {t.batch.rowActionEvidence}
                      {r.citations.length > 0 ? (
                        <span className="ml-1 text-zinc-500">
                          ({r.citations.length})
                        </span>
                      ) : null}
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
