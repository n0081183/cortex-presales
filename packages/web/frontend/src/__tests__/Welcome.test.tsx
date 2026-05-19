/**
 * Welcome screen tests.
 *
 * The contract:
 *   1. With no language in localStorage, the welcome screen renders
 *      bilingually so the user can pick either side.
 *   2. Clicking a language button persists the choice to
 *      localStorage and navigates to /verify.
 *   3. With a language already in localStorage, the welcome flow
 *      is skipped (the App routes straight to /verify).
 */
import { describe, expect, it } from "vitest";
import { fireEvent, screen } from "@testing-library/react";

import { App } from "@/App";
import { renderWithProviders } from "@/test-utils/render";

describe("Welcome", () => {
  it("shows bilingual welcome content when no language is set", () => {
    renderWithProviders(<App />, {
      initialLanguage: null,
      initialEntries: ["/"],
    });
    expect(screen.getByTestId("welcome-page")).toBeInTheDocument();
    expect(screen.getByTestId("choose-en")).toBeInTheDocument();
    expect(screen.getByTestId("choose-pl")).toBeInTheDocument();
    // Both language headlines are visible side-by-side.
    expect(screen.getByText(/Welcome · Witaj/)).toBeInTheDocument();
  });

  it("persists language choice to localStorage when EN is clicked", () => {
    renderWithProviders(<App />, {
      initialLanguage: null,
      initialEntries: ["/"],
    });
    fireEvent.click(screen.getByTestId("choose-en"));
    expect(localStorage.getItem("cortex-presales.language")).toBe("en");
  });

  it("persists Polish when PL is clicked", () => {
    renderWithProviders(<App />, {
      initialLanguage: null,
      initialEntries: ["/"],
    });
    fireEvent.click(screen.getByTestId("choose-pl"));
    expect(localStorage.getItem("cortex-presales.language")).toBe("pl");
  });

  it("skips welcome when language is already set", () => {
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialEntries: ["/"],
    });
    // Welcome is gone, the verify mode page should be present.
    expect(screen.queryByTestId("welcome-page")).not.toBeInTheDocument();
    expect(screen.getByTestId("verify-form")).toBeInTheDocument();
  });
});
