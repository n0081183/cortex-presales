/**
 * Test render helper.
 *
 * Wraps a component in the providers it needs to behave like it
 * does at runtime: React Query (so hooks like `useQuery` don't
 * throw), Router (so `useNavigate` etc. work), Language.
 *
 * `renderApp` is a convenience for full-app tests; `renderWithProviders`
 * is for component tests where you supply your own route.
 */
import { ReactNode } from "react";
import { render, RenderOptions } from "@testing-library/react";
import { BrowserRouter, MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { AuthProvider } from "@/auth";
import { LanguageProvider } from "@/i18n";
import type { Language } from "@/api/types";

interface Options extends RenderOptions {
  initialLanguage?: Language | null;
  initialEntries?: string[];
  useMemoryRouter?: boolean;
  /**
   * Initial token for the AuthProvider. Use ``null`` to start signed
   * out and trigger the prompt. Use ``"dev-token"`` (or any string)
   * to start signed-in. Defaults to ``"test-token"`` so existing
   * tests don't have to think about the prompt.
   */
  initialToken?: string | null;
}

export function renderWithProviders(
  ui: ReactNode,
  {
    initialLanguage = "en",
    initialEntries = ["/"],
    useMemoryRouter = true,
    initialToken = "test-token",
    ...rest
  }: Options = {},
) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });

  const Router = useMemoryRouter ? MemoryRouter : BrowserRouter;
  const routerProps = useMemoryRouter ? { initialEntries } : {};

  return render(
    <QueryClientProvider client={queryClient}>
      <Router {...routerProps}>
        <AuthProvider initialToken={initialToken}>
          <LanguageProvider initialLanguage={initialLanguage}>
            {ui}
          </LanguageProvider>
        </AuthProvider>
      </Router>
    </QueryClientProvider>,
    rest,
  );
}
