/**
 * EvidencePanel + RecommendBanner tests.
 *
 * EvidencePanel: opens via the UI store, shows the citation
 * snippet, closes via the X button and via the Escape key.
 *
 * RecommendBanner: renders in both languages and contains the
 * "exploratory mode" wording (so it's never mistaken for a verdict).
 */
import { describe, expect, it } from "vitest";
import { act, fireEvent, screen } from "@testing-library/react";

import { EvidencePanel } from "@/components/EvidencePanel";
import { RecommendBanner } from "@/components/RecommendBanner";
import type { Citation } from "@/api/types";
import { useUiStore } from "@/store";
import { renderWithProviders } from "@/test-utils/render";

const CITATION: Citation = {
  citation_id: "cite_001",
  chunk_id: "ch_001",
  publication_id: "xsiam-overview",
  source_url: "https://docs.example/xsiam",
  breadcrumb: ["XSIAM", "UEBA"],
  snippet: "UEBA is provided natively by Cortex XSIAM.",
  matched_text: null,
  char_offset_start: 5,
  char_offset_end: 9,
};

describe("EvidencePanel", () => {
  it("does not render when no citation is open", () => {
    useUiStore.setState({ evidenceCitation: null });
    renderWithProviders(<EvidencePanel />, { initialLanguage: "en" });
    expect(screen.queryByTestId("evidence-panel")).not.toBeInTheDocument();
  });

  it("renders the citation when one is open", () => {
    renderWithProviders(<EvidencePanel />, { initialLanguage: "en" });
    act(() => {
      useUiStore.setState({ evidenceCitation: CITATION });
    });
    expect(screen.getByTestId("evidence-panel")).toBeInTheDocument();
    expect(
      screen.getByText("UEBA is provided natively by Cortex XSIAM."),
    ).toBeInTheDocument();
    // Source URL is a link.
    const link = screen.getByText(CITATION.source_url);
    expect(link.tagName.toLowerCase()).toBe("a");
  });

  it("closes via the close button", () => {
    renderWithProviders(<EvidencePanel />, { initialLanguage: "en" });
    act(() => {
      useUiStore.setState({ evidenceCitation: CITATION });
    });
    fireEvent.click(screen.getByTestId("evidence-close"));
    expect(screen.queryByTestId("evidence-panel")).not.toBeInTheDocument();
  });

  it("closes via Escape key", () => {
    renderWithProviders(<EvidencePanel />, { initialLanguage: "en" });
    act(() => {
      useUiStore.setState({ evidenceCitation: CITATION });
    });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("evidence-panel")).not.toBeInTheDocument();
  });
});

describe("RecommendBanner", () => {
  it("renders an exploratory-mode warning in English", () => {
    renderWithProviders(<RecommendBanner />, { initialLanguage: "en" });
    expect(screen.getByTestId("recommend-banner")).toBeInTheDocument();
    expect(screen.getByText(/Exploratory mode/)).toBeInTheDocument();
    expect(
      screen.getByText(/not evidence-grounded verification/),
    ).toBeInTheDocument();
  });

  it("renders the equivalent warning in Polish", () => {
    renderWithProviders(<RecommendBanner />, { initialLanguage: "pl" });
    expect(screen.getByText(/Tryb eksploracyjny/)).toBeInTheDocument();
    expect(
      screen.getByText(/NIE JEST weryfikacją/),
    ).toBeInTheDocument();
  });
});
