"use client";
/**
 * The file field of an answer form: picking a file uploads it (the page supplies how) and the
 * answer holds the document id the API gave it.
 */
import type { WidgetProps } from "@rjsf/utils";
import { useState } from "react";

export type UploadFile = (file: File) => Promise<{ document_id: string; title?: string }>;

export function DocumentWidget({ id, value, onChange, disabled, registry, name }: WidgetProps) {
  const upload = (registry.formContext as { upload?: UploadFile } | undefined)?.upload;
  const [file, setFile] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!upload) {
    // no way to upload here: the id of a document the package already holds
    return <input id={id} type="text" value={String(value ?? "")} placeholder="Document id" disabled={disabled} onChange={(e) => onChange(e.target.value || undefined)} />;
  }
  const pick = async (picked: File) => {
    setBusy(true);
    setError(null);
    onChange(undefined);
    try {
      const doc = await upload(picked);
      setFile(picked.name);
      onChange(doc.document_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex flex-col gap-1">
      <input
        id={id}
        type="file"
        accept={name?.startsWith("schedule") ? ".xer,.xml,.csv,.xlsx" : "application/pdf,image/png,image/jpeg,image/webp,image/gif"}
        disabled={disabled || busy}
        onChange={(e) => {
          const picked = e.target.files?.[0];
          e.currentTarget.value = "";
          if (picked) void pick(picked);
        }}
      />
      <span className="text-xs text-muted-foreground" role="status">
        {busy ? "Uploading…" : value ? `Uploaded${file ? `: ${file}` : ""}` : ""}
      </span>
      {error && <span className="text-xs text-destructive" role="alert">Not uploaded: {error}</span>}
    </div>
  );
}
