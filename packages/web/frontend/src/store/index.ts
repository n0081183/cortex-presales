/**
 * App-wide state.
 *
 * Two stores:
 *
 *   `useResultsStore` — cross-mode result cache. Switching modes
 *     keeps the previous mode's last result intact (the user can
 *     navigate to Batch, glance at Verify's last verdict, and come
 *     back). Cleared only via explicit `clear()` actions or by
 *     submitting a new query in that mode.
 *
 *   `useUiStore` — UI-only chrome state: which slide-overs are
 *     open, which evidence row is selected, etc. Doesn't survive
 *     a reload (deliberate — the chrome should reset on revisit).
 *
 * Both use Zustand's create() with no middleware: the state is
 * small enough that persist + devtools middleware would be overhead
 * without payoff.
 */
import { create } from "zustand";

import type {
  BatchProgress,
  Citation,
  GenerateResponse,
  IntakeResponse,
  RecommendResponse,
  VerifyResponse,
} from "@/api/types";

interface ResultsState {
  verify: VerifyResponse | null;
  generate: GenerateResponse | null;
  recommend: RecommendResponse | null;
  intake: IntakeResponse | null;
  batch: { progress: BatchProgress; exportedAt: string | null } | null;

  setVerify: (r: VerifyResponse | null) => void;
  setGenerate: (r: GenerateResponse | null) => void;
  setRecommend: (r: RecommendResponse | null) => void;
  setIntake: (r: IntakeResponse | null) => void;
  setBatch: (
    progress: BatchProgress | null,
    exportedAt?: string | null,
  ) => void;
  markBatchExported: () => void;
  clearAll: () => void;
}

export const useResultsStore = create<ResultsState>((set) => ({
  verify: null,
  generate: null,
  recommend: null,
  intake: null,
  batch: null,

  setVerify: (r) => set({ verify: r }),
  setGenerate: (r) => set({ generate: r }),
  setRecommend: (r) => set({ recommend: r }),
  setIntake: (r) => set({ intake: r, batch: null }),
  setBatch: (progress, exportedAt = null) =>
    set({
      batch: progress
        ? { progress, exportedAt }
        : null,
    }),
  markBatchExported: () =>
    set((s) =>
      s.batch
        ? { batch: { ...s.batch, exportedAt: new Date().toISOString() } }
        : s,
    ),
  clearAll: () =>
    set({
      verify: null, generate: null, recommend: null,
      intake: null, batch: null,
    }),
}));

interface UiState {
  diagnosticsOpen: boolean;
  syncLogOpen: boolean;
  evidenceCitation: Citation | null;
  setDiagnosticsOpen: (open: boolean) => void;
  setSyncLogOpen: (open: boolean) => void;
  openEvidence: (citation: Citation) => void;
  closeEvidence: () => void;
}

export const useUiStore = create<UiState>((set) => ({
  diagnosticsOpen: false,
  syncLogOpen: false,
  evidenceCitation: null,
  setDiagnosticsOpen: (open) => set({ diagnosticsOpen: open }),
  setSyncLogOpen: (open) => set({ syncLogOpen: open }),
  openEvidence: (citation) => set({ evidenceCitation: citation }),
  closeEvidence: () => set({ evidenceCitation: null }),
}));
