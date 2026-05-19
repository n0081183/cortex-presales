/**
 * FileUpload — drag-and-drop file picker for PDF/DOCX uploads.
 *
 * The component is purely UI: the parent does the actual `api.intakeUpload`
 * call. We accept a single file at a time (batch UI doesn't merge
 * multiple PDFs), validate the extension client-side, and pass the
 * File object up via `onFile`.
 *
 * The drop zone is also a click target (the whole zone is a button)
 * so keyboard users can activate it with Enter/Space.
 */
import { useCallback, useRef, useState } from "react";
import { useLanguage } from "@/i18n";

const ACCEPTED = new Set([".pdf", ".docx"]);

interface Props {
  onFile: (file: File) => void;
  disabled?: boolean;
}

export function FileUpload({ onFile, disabled = false }: Props) {
  const { t } = useLanguage();
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [rejectReason, setRejectReason] = useState<string | null>(null);

  const handleFile = useCallback((file: File) => {
    const name = file.name.toLowerCase();
    const ext = "." + (name.split(".").pop() || "");
    if (!ACCEPTED.has(ext)) {
      setRejectReason(t.errors.uploadFailed + " (" + ext + ")");
      return;
    }
    if (file.size > 25 * 1024 * 1024) {
      setRejectReason(t.errors.uploadTooLarge);
      return;
    }
    setRejectReason(null);
    onFile(file);
  }, [onFile, t]);

  const openPicker = () => {
    if (disabled) return;
    inputRef.current?.click();
  };

  return (
    <div>
      <button
        type="button"
        onClick={openPicker}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            openPicker();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (disabled) return;
          const file = e.dataTransfer.files?.[0];
          if (file) handleFile(file);
        }}
        disabled={disabled}
        data-testid="file-upload-zone"
        className={
          "w-full px-6 py-8 border-2 border-dashed rounded-md " +
          "flex flex-col items-center text-center transition-colors " +
          "focus-visible:ring-2 ring-accent-600 ring-offset-1 " +
          (dragging
            ? "border-accent-600 bg-accent-50"
            : "border-zinc-300 bg-white hover:border-zinc-400") +
          (disabled ? " opacity-50 cursor-not-allowed" : " cursor-pointer")
        }
      >
        <p className="text-sm font-medium text-zinc-800">
          {t.fields.uploadDragDrop}
        </p>
        <p className="text-xs text-zinc-500 mt-0.5">
          {t.fields.uploadOrClick}
        </p>
        <p className="text-xs text-zinc-400 mt-3 font-mono">
          {t.fields.uploadAccepted}
        </p>
      </button>
      <input
        ref={inputRef}
        type="file"
        accept=".pdf,.docx,application/pdf"
        className="sr-only"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) handleFile(file);
          // Reset so the same file can be re-uploaded after a parse retry.
          e.target.value = "";
        }}
        data-testid="file-upload-input"
      />
      {rejectReason ? (
        <p
          role="alert"
          className="mt-2 text-xs text-red-700"
          data-testid="file-upload-error"
        >
          {rejectReason}
        </p>
      ) : null}
    </div>
  );
}
