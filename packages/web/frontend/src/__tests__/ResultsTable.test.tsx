/**
 * ResultsTable tests — purely presentational, no fetch needed.
 *
 * Exercises:
 *   * Confidence sort toggles ascending ↔ descending on header click.
 *   * Verdict filter narrows the row count.
 *   * Confidence-range filter narrows the row count.
 *   * Filtering everything out shows the "no results" row.
 *   * The Evidence button is disabled for rows without citations,
 *     and clicking it for a row with citations fires the callback
 *     with the row id + first citation.
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";

import { ResultsTable } from "@/components/ResultsTable";
import type { BatchResultRow, Citation } from "@/api/types";
import { renderWithProviders } from "@/test-utils/render";

function citation(id: string): Citation {
  return {
    citation_id: id,
    chunk_id: "c" + id,
    publication_id: "pub-" + id,
    source_url: "https://example.org/" + id,
    breadcrumb: [],
    snippet: "snippet " + id,
    matched_text: null,
    char_offset_start: 0,
    char_offset_end: 0,
  };
}

const ROWS: BatchResultRow[] = [
  {
    requirement_id: "r1",
    requirement_text: "Alpha — UEBA native",
    section_path: ["Requirements"],
    support_kind: "native",
    confidence: 0.92,
    inconclusive_reason: null,
    requires_dc_review: false,
    answer_text: "ok",
    answer_markdown: "",
    citations: [citation("c001")],
    completed_at: "2024-01-01T00:00:00Z",
  },
  {
    requirement_id: "r2",
    requirement_text: "Beta — add-on path",
    section_path: ["Requirements"],
    support_kind: "addon",
    confidence: 0.66,
    inconclusive_reason: null,
    requires_dc_review: true,
    answer_text: "via xsoar",
    answer_markdown: "",
    citations: [citation("c002")],
    completed_at: "2024-01-01T00:00:00Z",
  },
  {
    requirement_id: "r3",
    requirement_text: "Gamma — inconclusive",
    section_path: ["Requirements"],
    support_kind: "inconclusive",
    confidence: 0.12,
    inconclusive_reason: "no_evidence",
    requires_dc_review: true,
    answer_text: "no evidence",
    answer_markdown: "",
    citations: [],
    completed_at: "2024-01-01T00:00:00Z",
  },
];

describe("ResultsTable", () => {
  it("renders all rows by default", () => {
    renderWithProviders(<ResultsTable rows={ROWS} onOpenEvidence={() => {}} />);
    expect(screen.getAllByTestId("result-row")).toHaveLength(3);
  });

  it("filters by verdict", () => {
    renderWithProviders(<ResultsTable rows={ROWS} onOpenEvidence={() => {}} />);
    fireEvent.change(screen.getByTestId("filter-verdict"), {
      target: { value: "native" },
    });
    const rows = screen.getAllByTestId("result-row");
    expect(rows).toHaveLength(1);
    expect(within(rows[0]).getByText(/Alpha/)).toBeInTheDocument();
  });

  it("filters by minimum confidence", () => {
    renderWithProviders(<ResultsTable rows={ROWS} onOpenEvidence={() => {}} />);
    fireEvent.change(screen.getByTestId("filter-confidence"), {
      target: { value: "70" },
    });
    expect(screen.getAllByTestId("result-row")).toHaveLength(1);
  });

  it("shows the empty state row when the filter removes everything", () => {
    renderWithProviders(<ResultsTable rows={ROWS} onOpenEvidence={() => {}} />);
    fireEvent.change(screen.getByTestId("filter-confidence"), {
      target: { value: "100" },
    });
    expect(screen.queryByTestId("result-row")).not.toBeInTheDocument();
    expect(screen.getByText(/No results/i)).toBeInTheDocument();
  });

  it("toggles confidence sort direction on header click", () => {
    renderWithProviders(<ResultsTable rows={ROWS} onOpenEvidence={() => {}} />);
    // Default is confidence desc — first row is Alpha (0.92).
    let rows = screen.getAllByTestId("result-row");
    expect(within(rows[0]).getByText(/Alpha/)).toBeInTheDocument();
    // Click the confidence header once — flips to asc.
    fireEvent.click(screen.getByTestId("th-confidence"));
    rows = screen.getAllByTestId("result-row");
    expect(within(rows[0]).getByText(/Gamma/)).toBeInTheDocument();
  });

  it("disables Evidence for rows with no citations and fires the callback otherwise", () => {
    const onOpen = vi.fn();
    renderWithProviders(<ResultsTable rows={ROWS} onOpenEvidence={onOpen} />);
    // r3 has zero citations.
    const r3Button = screen.getByTestId("row-evidence-r3");
    expect(r3Button).toBeDisabled();
    // r1 has citations.
    fireEvent.click(screen.getByTestId("row-evidence-r1"));
    expect(onOpen).toHaveBeenCalledWith("r1", expect.objectContaining({
      citation_id: "c001",
    }));
  });
});
