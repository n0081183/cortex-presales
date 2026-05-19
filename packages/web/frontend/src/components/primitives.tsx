/**
 * Small UI primitives.
 *
 * `VerdictBadge` — colored token for one of native/addon/unsupported/
 *   inconclusive. Same component anywhere a verdict shows up so the
 *   color and capitalization stay consistent.
 *
 * `ConfidenceBar` — a thin bar 0..1 with the numeric value on the
 *   right. Used in tables and detail panels.
 *
 * `EmptyState`, `LoadingSkeleton`, `ErrorState`, `SuccessNote` —
 *   the four "ambient" states. Empty/loading/error always have a
 *   primary action attached so the user knows the next step.
 */
import { useLanguage } from "@/i18n";
import type { SupportKind } from "@/api/types";

export function VerdictBadge({ kind }: { kind: SupportKind }) {
  const { t } = useLanguage();
  const label = {
    native: "native",
    addon: "add-on",
    unsupported: "unsupported",
    inconclusive: t.verify.inconclusiveTitle.toLowerCase(),
  }[kind];
  const cls = {
    native: "badge-native",
    addon: "badge-addon",
    unsupported: "badge-unsupported",
    inconclusive: "badge-inconclusive",
  }[kind];
  return <span className={cls}>{label}</span>;
}

export function ConfidenceBar({ value }: { value: number }) {
  const pct = Math.round(Math.max(0, Math.min(1, value)) * 100);
  // Color band: <50% red, 50-75% amber, ≥75% emerald. These are
  // visual hints only — the calibrated threshold for DC review is
  // a separate signal on the verdict itself.
  const cls =
    pct >= 75
      ? "bg-emerald-600"
      : pct >= 50
        ? "bg-amber-500"
        : "bg-red-600";
  return (
    <div className="flex items-center gap-2" aria-label={`confidence ${pct}%`}>
      <div className="h-1.5 w-20 bg-zinc-200 rounded-sm overflow-hidden">
        <div
          className={`h-full ${cls}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="text-xs tabular-nums text-zinc-700 min-w-[2.5rem]">
        {pct}%
      </span>
    </div>
  );
}

interface EmptyStateProps {
  title: string;
  hint: string;
  action?: React.ReactNode;
}

export function EmptyState({ title, hint, action }: EmptyStateProps) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="card flex flex-col items-center text-center px-6 py-12"
    >
      <div className="w-10 h-10 rounded-full bg-zinc-100 border border-zinc-200 mb-4" />
      <h3 className="text-base font-medium text-zinc-900 mb-1">{title}</h3>
      <p className="text-sm text-zinc-600 max-w-md">{hint}</p>
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
}

export function LoadingSkeleton({
  rows = 4,
  className = "",
}: {
  rows?: number;
  className?: string;
}) {
  return (
    <div
      className={`card p-4 space-y-3 ${className}`}
      role="status"
      aria-busy="true"
      aria-live="polite"
    >
      {Array.from({ length: rows }).map((_, i) => (
        <div
          key={i}
          className="skeleton h-3"
          style={{ width: `${70 - i * 5}%` }}
        />
      ))}
    </div>
  );
}

interface ErrorStateProps {
  title: string;
  detail?: string;
  retry?: () => void;
}

export function ErrorState({ title, detail, retry }: ErrorStateProps) {
  const { t } = useLanguage();
  return (
    <div
      role="alert"
      className="banner-error rounded flex items-start gap-3"
    >
      <div className="w-1 self-stretch bg-red-600 rounded-l -mx-4 -my-2.5" />
      <div className="flex-1">
        <p className="font-medium">{title}</p>
        {detail ? (
          <p className="mt-0.5 text-red-800/90 text-xs">{detail}</p>
        ) : null}
      </div>
      {retry ? (
        <button onClick={retry} className="btn-secondary">
          {t.errors.tryAgain}
        </button>
      ) : null}
    </div>
  );
}

export function SuccessNote({ children }: { children: React.ReactNode }) {
  return (
    <div
      role="status"
      className="banner rounded bg-emerald-50 border-emerald-200 text-emerald-900"
    >
      {children}
    </div>
  );
}

export function InfoBanner({
  title,
  body,
}: {
  title: string;
  body: React.ReactNode;
}) {
  return (
    <div role="status" className="banner-info rounded">
      <p className="font-medium">{title}</p>
      <p className="mt-0.5 text-sky-900/90 text-xs">{body}</p>
    </div>
  );
}

/**
 * Spinner — used only inside small buttons to indicate inflight
 * actions. For panel-level loading use LoadingSkeleton.
 */
export function Spinner({ size = 14 }: { size?: number }) {
  return (
    <span
      role="img"
      aria-label="loading"
      className="inline-block animate-spin rounded-full border-2 border-current border-r-transparent align-text-bottom"
      style={{ width: size, height: size }}
    />
  );
}
