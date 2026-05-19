/**
 * RequirementPreview — editable rows after intake parse.
 *
 * The intake step returns N extracted requirements. The user reviews
 * each row, optionally edits the text, and toggles per-row exclusion
 * before running the batch.
 *
 * This stays a "compact table" rather than a card list because the
 * user is typically deciding which of 20-60 rows to keep, and
 * comparing them side-by-side matters. We keep editing inline (one
 * row enters edit mode at a time) instead of opening a modal — for
 * RFP-style work, the user often makes many small edits in sequence.
 */
import { useState } from "react";

import { useLanguage, fmt } from "@/i18n";
import type { IntakeRequirement } from "@/api/types";

interface Props {
  intakeId: string;
  filename: string;
  requirements: IntakeRequirement[];
  onChange: (next: IntakeRequirement[]) => void;
}

export function RequirementPreview({
  intakeId, filename, requirements, onChange,
}: Props) {
  const { t } = useLanguage();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftText, setDraftText] = useState("");

  const queued = requirements.filter((r) => !r.is_excluded).length;
  const excluded = requirements.length - queued;

  function updateRow(id: string, patch: Partial<IntakeRequirement>) {
    onChange(
      requirements.map((r) =>
        r.requirement_id === id ? { ...r, ...patch } : r,
      ),
    );
  }

  return (
    <section className="card" aria-labelledby="preview-header">
      <header className="card-header">
        <div>
          <h2
            id="preview-header"
            className="text-base font-semibold text-zinc-900"
          >
            {t.batch.previewHeader}
          </h2>
          <p className="text-xs text-zinc-500 mt-0.5">
            {fmt(t.batch.extractedCount, {
              n: requirements.length,
              filename,
            })}
            {" · "}
            {fmt(t.batch.queuedCount, { n: queued, x: excluded })}
          </p>
        </div>
      </header>
      <div className="card-body p-0">
        <p className="px-4 py-2 text-xs text-zinc-500 border-b border-zinc-200">
          {t.batch.previewHelp}
        </p>
        <table
          className="data-table"
          data-testid="requirement-preview-table"
        >
          <thead>
            <tr>
              <th style={{ width: "44px" }}></th>
              <th>{t.fields.requirementText}</th>
              <th style={{ width: "180px" }}>{t.fields.sectionPath}</th>
              <th style={{ width: "60px" }}>{t.fields.pageNumber}</th>
              <th style={{ width: "110px" }}></th>
            </tr>
          </thead>
          <tbody>
            {requirements.map((r) => {
              const editing = editingId === r.requirement_id;
              return (
                <tr
                  key={r.requirement_id}
                  className={r.is_excluded ? "opacity-50" : ""}
                  data-testid="requirement-row"
                  data-excluded={r.is_excluded || undefined}
                >
                  <td>
                    <input
                      type="checkbox"
                      checked={!r.is_excluded}
                      onChange={(e) =>
                        updateRow(r.requirement_id, {
                          is_excluded: !e.target.checked,
                        })
                      }
                      aria-label={
                        r.is_excluded
                          ? t.fields.includeRow
                          : t.fields.excludeRow
                      }
                    />
                  </td>
                  <td>
                    {editing ? (
                      <textarea
                        autoFocus
                        className="textarea text-sm min-h-[60px]"
                        value={draftText}
                        onChange={(e) => setDraftText(e.target.value)}
                      />
                    ) : (
                      <span className="leading-snug">{r.text}</span>
                    )}
                  </td>
                  <td className="text-xs text-zinc-500">
                    {r.section_path.join(" › ") || "—"}
                  </td>
                  <td className="text-xs text-zinc-500 tabular-nums">
                    {r.page_number ?? "—"}
                  </td>
                  <td>
                    {editing ? (
                      <div className="flex gap-1">
                        <button
                          type="button"
                          className="btn-primary text-xs py-0.5 px-2"
                          onClick={() => {
                            updateRow(r.requirement_id, {
                              text: draftText.trim() || r.text,
                            });
                            setEditingId(null);
                          }}
                        >
                          {t.common.save}
                        </button>
                        <button
                          type="button"
                          className="btn-ghost text-xs py-0.5 px-2"
                          onClick={() => setEditingId(null)}
                        >
                          {t.common.cancel}
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="btn-ghost text-xs py-0.5 px-2"
                        onClick={() => {
                          setEditingId(r.requirement_id);
                          setDraftText(r.text);
                        }}
                      >
                        {t.common.edit}
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
