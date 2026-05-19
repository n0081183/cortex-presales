/**
 * ProductMultiSelect — required field for VERIFY / GENERATE / BATCH.
 *
 * Render as a list of selected products (each removable) plus a
 * dropdown to add more. We deliberately avoid the "chip combobox"
 * pattern from form libraries because (a) keyboard nav is fiddly
 * and (b) the user pool is technical and prefers explicit lists.
 *
 * Validation: marked invalid (red border, helper text) when
 * `value` is empty and `showError` is true. The parent controls
 * `showError` so we only flag a missing scope after a submit
 * attempt, never just on focus loss.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";
import { useLanguage } from "@/i18n";

interface Props {
  value: string[];
  onChange: (next: string[]) => void;
  showError?: boolean;
}

export function ProductMultiSelect({
  value, onChange, showError = false,
}: Props) {
  const { t } = useLanguage();
  const { data, isLoading, error } = useQuery({
    queryKey: ["products"],
    queryFn: api.listProducts,
    staleTime: 5 * 60 * 1000,
  });

  const products = data ?? [];
  const available = useMemo(
    () => products.filter((p) => !value.includes(p.product_id)),
    [products, value],
  );

  const [picking, setPicking] = useState(false);
  const invalid = showError && value.length === 0;

  return (
    <div>
      <label className="label label-required">
        {t.fields.productScope}
      </label>
      <p className="text-xs text-zinc-500 mb-2">
        {t.fields.productScopeHelp}
      </p>
      <div
        className={
          "card p-2 min-h-[44px] flex flex-wrap gap-1.5 " +
          (invalid ? "border-red-400" : "")
        }
        aria-invalid={invalid || undefined}
        data-testid="product-multi-select"
      >
        {value.length === 0 ? (
          <span className="text-sm text-zinc-400 px-1.5 py-0.5">
            {t.fields.productScopeNone}
          </span>
        ) : (
          value.map((pid) => {
            const p = products.find((x) => x.product_id === pid);
            return (
              <button
                key={pid}
                type="button"
                onClick={() => onChange(value.filter((x) => x !== pid))}
                className="inline-flex items-center gap-1 px-2 py-0.5 text-xs
                           rounded border border-accent-200 bg-accent-50
                           text-accent-800 hover:border-accent-400"
                aria-label={`Remove ${pid}`}
              >
                <span>{p?.display_name ?? pid}</span>
                <span aria-hidden="true">×</span>
              </button>
            );
          })
        )}
        {picking ? (
          <select
            autoFocus
            className="select text-xs py-1 max-w-[240px]"
            value=""
            onChange={(e) => {
              if (e.target.value) {
                onChange([...value, e.target.value]);
              }
              setPicking(false);
            }}
            onBlur={() => setPicking(false)}
          >
            <option value="">— select —</option>
            {available.map((p) => (
              <option key={p.product_id} value={p.product_id}>
                {p.display_name}
              </option>
            ))}
          </select>
        ) : (
          <button
            type="button"
            onClick={() => setPicking(true)}
            className="btn-ghost text-xs py-0.5 px-2"
            disabled={isLoading || available.length === 0}
          >
            {value.length === 0
              ? t.fields.pickProduct
              : t.fields.pickProductMore}
          </button>
        )}
      </div>
      {error ? (
        <p className="mt-1 text-xs text-red-700">
          {t.errors.network}
        </p>
      ) : null}
      {invalid ? (
        <p className="mt-1 text-xs text-red-700">
          {t.common.required}
        </p>
      ) : null}
    </div>
  );
}
