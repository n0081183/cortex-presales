/**
 * Application entry. Wraps the router in:
 *   * QueryClientProvider — React Query, used for all server state
 *     (products list, diagnostics, sync status, batch polling).
 *     Default options: retry: 1 (so transient failures don't spam
 *     the server), refetchOnWindowFocus: false (we're not a dashboard,
 *     opening another tab shouldn't trigger a refetch).
 *   * LanguageProvider — supplies `lang` + `t` to every child.
 *   * BrowserRouter — standard HTML5 routing.
 */
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { App } from "./App";
import { AuthProvider } from "./auth";
import { LanguageProvider } from "./i18n";

import "./styles/index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 30_000,
    },
  },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <LanguageProvider>
            <App />
          </LanguageProvider>
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
