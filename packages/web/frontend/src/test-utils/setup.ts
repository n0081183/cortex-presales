/**
 * Vitest + RTL setup.
 *
 * Imports jest-dom matchers so `expect(el).toBeInTheDocument()`
 * and friends are available. Runs `cleanup()` after every test to
 * unmount the React tree, otherwise state from one test leaks into
 * the next when both render the same component.
 *
 * Also resets:
 *   * localStorage + sessionStorage (jsdom provides one, but we want
 *     a clean slate)
 *   * the global Zustand stores (`useResultsStore`, `useUiStore`),
 *     since Zustand stores are module-singletons and would otherwise
 *     leak verify/intake/batch results from test to test.
 *
 * Installs a default fetch mock that handles ``/api/whoami`` with a
 * synthetic identity. The AuthShell calls whoami on every mount, and
 * a hanging fetch would leave the bootstrap skeleton on screen
 * indefinitely. Per-test ``vi.stubGlobal('fetch', ...)`` overrides
 * this default for tests that need specific behavior; the override
 * just needs to handle ``/api/whoami`` itself (most do already, since
 * they mock multiple endpoints).
 */
import "@testing-library/jest-dom";
import { afterEach, beforeEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";

import { useResultsStore, useUiStore } from "@/store";

const initialResults = useResultsStore.getState();
const initialUi = useUiStore.getState();

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

beforeEach(() => {
  if (typeof localStorage !== "undefined") {
    localStorage.clear();
  }
  if (typeof sessionStorage !== "undefined") {
    sessionStorage.clear();
  }
  useResultsStore.setState(initialResults, true);
  useUiStore.setState(initialUi, true);
  // Default fetch: whoami succeeds, everything else 404s. Tests
  // that need real fetches override with vi.stubGlobal.
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (typeof url === "string" && url.endsWith("/api/whoami")) {
      return new Response(
        JSON.stringify({
          user_id: "test-user", auth_disabled: false, is_admin: false,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }
    return new Response(JSON.stringify({ detail: "not mocked" }), {
      status: 404, headers: { "content-type": "application/json" },
    });
  }));
});
