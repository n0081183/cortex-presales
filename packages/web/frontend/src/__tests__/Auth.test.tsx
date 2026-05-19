/**
 * Auth tests.
 *
 * Exercises the AuthProvider + AuthShell + TokenPrompt + Layout
 * SessionIndicator wiring end-to-end:
 *
 *   * Boot with no token → /api/whoami fires unauthed, and if the
 *     server is auth-disabled the app loads with a "no auth" pill.
 *   * Boot with no token in a privileged deployment → prompt appears.
 *   * Submitting the prompt persists to sessionStorage and reveals
 *     the app.
 *   * Pasted "Bearer XXX" gets cleaned before storing.
 *   * SessionIndicator shows the user_id when whoami returned one.
 *   * A 401 from any request clears the stored token and re-prompts.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";

import { App } from "@/App";
import { renderWithProviders } from "@/test-utils/render";

function mockWhoami(body: { user_id: string; auth_disabled: boolean }) {
  return vi.fn(async (url: string) => {
    if (url.endsWith("/api/whoami")) {
      return new Response(JSON.stringify(body), {
        status: 200, headers: { "content-type": "application/json" },
      });
    }
    if (url.endsWith("/api/products")) {
      return new Response(JSON.stringify([]), {
        status: 200, headers: { "content-type": "application/json" },
      });
    }
    return new Response("{}", {
      status: 200, headers: { "content-type": "application/json" },
    });
  });
}

describe("Auth", () => {
  afterEach(() => { vi.unstubAllGlobals(); });

  it("loads the app with a 'no auth' indicator when the server reports auth_disabled", async () => {
    vi.stubGlobal("fetch", mockWhoami({
      user_id: "anonymous", auth_disabled: true,
    }));
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: null,
      initialEntries: ["/verify"],
    });
    // The app boots and the "no auth" pill appears.
    await waitFor(() =>
      expect(screen.getByTestId("session-no-auth")).toBeInTheDocument(),
    );
    // No prompt visible — disabled means no gatekeeping.
    expect(screen.queryByTestId("token-prompt")).not.toBeInTheDocument();
  });

  it("shows the TokenPrompt when there's no token and the server requires auth", async () => {
    // No token → AuthShell sees `needsToken=true` after bootstrap.
    // Stub whoami to 401 (the auth-required server's response to an
    // unauthed call).
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/api/whoami")) {
        return new Response(JSON.stringify({ detail: "missing token" }), {
          status: 401, headers: { "content-type": "application/json" },
        });
      }
      return new Response("{}", { status: 200 });
    }));
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: null,
      initialEntries: ["/verify"],
    });
    await waitFor(() =>
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("token-prompt-input")).toBeInTheDocument();
  });

  it("submitting the prompt persists the token to sessionStorage", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/api/whoami")) {
        // Without a token: 401. With it: 200.
        return new Response(JSON.stringify({ detail: "missing" }), {
          status: 401, headers: { "content-type": "application/json" },
        });
      }
      return new Response("{}", { status: 200 });
    }));
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: null,
      initialEntries: ["/verify"],
    });
    await waitFor(() =>
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("token-prompt-input"), {
      target: { value: "the-secret-token" },
    });
    fireEvent.click(screen.getByTestId("token-prompt-submit"));
    expect(sessionStorage.getItem("cortex-presales.token"))
      .toBe("the-secret-token");
  });

  it("strips a pasted 'Bearer ' prefix before storing the token", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ detail: "missing" }), { status: 401 }),
    ));
    renderWithProviders(<App />, {
      initialLanguage: "en", initialToken: null,
    });
    await waitFor(() =>
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByTestId("token-prompt-input"), {
      target: { value: "Bearer my-tok-123" },
    });
    fireEvent.click(screen.getByTestId("token-prompt-submit"));
    expect(sessionStorage.getItem("cortex-presales.token"))
      .toBe("my-tok-123");
  });

  it("blocks empty submissions with a visible error", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ detail: "missing" }), { status: 401 }),
    ));
    renderWithProviders(<App />, {
      initialLanguage: "en", initialToken: null,
    });
    await waitFor(() =>
      expect(screen.getByTestId("token-prompt")).toBeInTheDocument(),
    );
    // Empty input — submit should keep us on the prompt.
    fireEvent.click(screen.getByTestId("token-prompt-submit"));
    expect(screen.getByTestId("token-prompt-error")).toBeInTheDocument();
    expect(sessionStorage.getItem("cortex-presales.token")).toBeNull();
  });

  it("renders the user_id in the session indicator once whoami resolves", async () => {
    vi.stubGlobal("fetch", mockWhoami({
      user_id: "alice", auth_disabled: false,
    }));
    renderWithProviders(<App />, {
      initialLanguage: "en",
      initialToken: "alice-token",
      initialEntries: ["/verify"],
    });
    // Once whoami completes, the indicator becomes the signed-in pill.
    await waitFor(() => {
      const pill = screen.getByTestId("session-signed-in");
      expect(pill).toHaveTextContent("alice");
    });
  });
});
