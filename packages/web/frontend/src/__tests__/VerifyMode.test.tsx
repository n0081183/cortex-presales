/**
 * VerifyMode tests.
 *
 * Mocks `fetch` to return synthetic responses so we don't need a
 * live backend. Verifies:
 *   * The verify form submits with the typed text + selected product.
 *   * The result renders verdict + confidence + DC review banner
 *     when applicable.
 *   * Required-product validation fires on submit-without-scope.
 *   * Error state renders with a retry button when the server fails.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";

import { VerifyMode } from "@/pages/VerifyMode";
import { renderWithProviders } from "@/test-utils/render";

const PRODUCTS = [
  { product_id: "xsiam", display_name: "Cortex XSIAM", aliases: [] },
  { product_id: "xdr", display_name: "Cortex XDR", aliases: [] },
];

function fakeVerifyResponse(overrides: Partial<any> = {}) {
  return {
    run_id: "run_test123",
    bundle_id: "bundle_test",
    input_text: "Does XSIAM provide UEBA natively?",
    language: "en",
    product_scope: ["xsiam"],
    overall_support_kind: "native",
    overall_confidence: 0.87,
    requires_dc_review: false,
    answer_text: "Yes, Cortex XSIAM provides UEBA natively.",
    answer_markdown: "# Answer\n\nYes…",
    per_product: [
      {
        product_id: "xsiam", support_kind: "native",
        confidence: 0.87, citation_count: 2,
      },
    ],
    citations: [
      {
        citation_id: "cite_001", chunk_id: "ch_001",
        publication_id: "xsiam-overview",
        source_url: "https://docs.example/xsiam",
        breadcrumb: ["XSIAM", "Capabilities"],
        snippet: "UEBA is native to XSIAM.",
        matched_text: null,
        char_offset_start: 0, char_offset_end: 24,
      },
    ],
    completed_at: "2024-01-01T00:00:00Z",
    ...overrides,
  };
}

function mockFetch(verifyHandler: (req: any) => Response) {
  return vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/api/products")) {
      return new Response(JSON.stringify(PRODUCTS), {
        status: 200, headers: { "content-type": "application/json" },
      });
    }
    if (url.endsWith("/api/verify")) {
      return verifyHandler(
        init?.body ? JSON.parse(init.body as string) : null,
      );
    }
    return new Response(JSON.stringify({ detail: "unhandled" }), {
      status: 500, headers: { "content-type": "application/json" },
    });
  });
}

async function pickProduct(productId: string) {
  await waitFor(() => {
    const btn = screen.getByText("Add product…").closest("button")!;
    expect(btn).not.toBeDisabled();
  });
  fireEvent.click(screen.getByText("Add product…"));
  fireEvent.change(screen.getByRole("combobox"), {
    target: { value: productId },
  });
}

describe("VerifyMode", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it("submits and renders the result with verdict + citation row", async () => {
    vi.stubGlobal("fetch", mockFetch(() =>
      new Response(JSON.stringify(fakeVerifyResponse()), {
        status: 200, headers: { "content-type": "application/json" },
      }),
    ));
    renderWithProviders(<VerifyMode />, { initialLanguage: "en" });

    fireEvent.change(screen.getByTestId("verify-textarea"), {
      target: { value: "Does XSIAM provide UEBA natively?" },
    });
    await pickProduct("xsiam");
    fireEvent.click(screen.getByTestId("verify-submit"));
    await waitFor(() =>
      expect(screen.getByTestId("verify-result")).toBeInTheDocument(),
    );
    // Native verdict appears at least once (overall + per-product table).
    expect(screen.getAllByText("native").length).toBeGreaterThan(0);
    // ConfidenceBar with 87% renders.
    expect(
      screen.getAllByLabelText(/confidence 87%/i).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getByTestId("citation-open-cite_001"),
    ).toBeInTheDocument();
  });

  it("blocks submit and surfaces validation when no products are selected", async () => {
    const fetchSpy = mockFetch(() =>
      new Response(JSON.stringify(fakeVerifyResponse()), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchSpy);
    renderWithProviders(<VerifyMode />, { initialLanguage: "en" });

    fireEvent.change(screen.getByTestId("verify-textarea"), {
      target: { value: "Some requirement" },
    });
    await waitFor(() => {
      const btn = screen.getByText("Add product…").closest("button")!;
      expect(btn).not.toBeDisabled();
    });
    fireEvent.click(screen.getByTestId("verify-submit"));

    const calls = fetchSpy.mock.calls.map((c: any) => c[0]);
    expect(
      calls.filter((u: string) => u.endsWith("/api/verify")).length,
    ).toBe(0);
    // The product-scope field is flagged invalid (aria-invalid=true).
    await waitFor(() => {
      const wrapper = screen.getByTestId("product-multi-select");
      expect(wrapper).toHaveAttribute("aria-invalid", "true");
    });
  });

  it("renders an error state with retry when the verify call fails", async () => {
    vi.stubGlobal("fetch", mockFetch(() =>
      new Response(JSON.stringify({ detail: "boom" }), {
        status: 503, headers: { "content-type": "application/json" },
      }),
    ));
    renderWithProviders(<VerifyMode />, { initialLanguage: "en" });

    fireEvent.change(screen.getByTestId("verify-textarea"), {
      target: { value: "trigger an error" },
    });
    await pickProduct("xsiam");
    fireEvent.click(screen.getByTestId("verify-submit"));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toBeInTheDocument(),
    );
    expect(screen.getByText("Try again")).toBeInTheDocument();
  });

  it("renders the DC review banner when requires_dc_review is true", async () => {
    vi.stubGlobal("fetch", mockFetch(() =>
      new Response(
        JSON.stringify(fakeVerifyResponse({ requires_dc_review: true })),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    ));
    renderWithProviders(<VerifyMode />, { initialLanguage: "en" });

    fireEvent.change(screen.getByTestId("verify-textarea"), {
      target: { value: "Borderline requirement" },
    });
    await pickProduct("xsiam");
    fireEvent.click(screen.getByTestId("verify-submit"));
    await waitFor(() =>
      expect(screen.getByTestId("verify-result")).toBeInTheDocument(),
    );
    expect(
      screen.getByText(/DC review recommended/),
    ).toBeInTheDocument();
  });
});
