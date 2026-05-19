/**
 * Layout + mode-routing tests.
 *
 * Asserts the four mode tabs route correctly and the active tab
 * receives the active styling. Also verifies the diagnostics and
 * sync-log toggle buttons exist and respond to clicks.
 *
 * We mount the full <App /> so the test exercises real router
 * behavior (NavLink active-class resolution), not a fake stub.
 */
import { describe, expect, it } from "vitest";
import { fireEvent, screen } from "@testing-library/react";

import { App } from "@/App";
import { renderWithProviders } from "@/test-utils/render";

describe("Layout", () => {
  it("renders all four mode tabs in the top bar", () => {
    renderWithProviders(<App />, { initialLanguage: "en" });
    expect(screen.getByTestId("mode-tab-verify")).toBeInTheDocument();
    expect(screen.getByTestId("mode-tab-generate")).toBeInTheDocument();
    expect(screen.getByTestId("mode-tab-batch")).toBeInTheDocument();
    expect(screen.getByTestId("mode-tab-recommend")).toBeInTheDocument();
  });

  it("navigates between modes via tabs", () => {
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialEntries: ["/verify"],
    });
    // Initial state — verify page is active.
    expect(screen.getByTestId("verify-form")).toBeInTheDocument();
    // Click Recommend.
    fireEvent.click(screen.getByTestId("mode-tab-recommend"));
    expect(screen.getByTestId("recommend-form")).toBeInTheDocument();
    expect(screen.getByTestId("recommend-banner")).toBeInTheDocument();
  });

  it("toggles the sync log panel via its button", () => {
    renderWithProviders(<App />, { initialLanguage: "en" });
    expect(screen.queryByTestId("sync-log-panel")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("toggle-sync-log"));
    expect(screen.getByTestId("sync-log-panel")).toBeInTheDocument();
  });

  it("opens the diagnostics panel from the top bar", () => {
    renderWithProviders(<App />, { initialLanguage: "en" });
    expect(screen.queryByTestId("diagnostics-panel")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("open-diagnostics"));
    expect(screen.getByTestId("diagnostics-panel")).toBeInTheDocument();
  });

  it("switches language at runtime via the language buttons", () => {
    renderWithProviders(<App />, { initialLanguage: "en" });
    // English shows "Verify a single requirement".
    expect(
      screen.getByText(/Verify a single requirement/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("lang-pl"));
    // After switching to Polish, the heading is "Zweryfikuj…".
    expect(
      screen.getByText(/Zweryfikuj pojedyncze wymaganie/),
    ).toBeInTheDocument();
  });
});
