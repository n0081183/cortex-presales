/**
 * ProgressBar — used in BATCH mode while the run is in flight.
 *
 * Visual: a thin bar (h-1.5) plus a small numeric label. We
 * deliberately avoid a determinate-indeterminate split because
 * the batch ALWAYS has a known total — the percentage is real
 * information, not a spinner imitating progress.
 */
interface Props {
  done: number;
  total: number;
  label?: string;
}

export function ProgressBar({ done, total, label }: Props) {
  const pct = total === 0 ? 0 : Math.round((done / total) * 100);
  return (
    <div
      role="progressbar"
      aria-valuenow={pct}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={label || "progress"}
      className="flex items-center gap-3"
    >
      <div className="h-1.5 flex-1 bg-zinc-200 rounded-sm overflow-hidden">
        <div
          className="h-full bg-accent-700 transition-all"
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="text-xs text-zinc-700 tabular-nums min-w-[6rem]">
        {done} / {total} · {pct}%
      </span>
    </div>
  );
}
