/** Shared empty / not-served / error / loading states. */
import { CircleAlert, PlugZap } from "lucide-react";
import type { ReactNode } from "react";

export function NotServed({ what, route }: { what: string; route: string }) {
  return (
    <div className="notice" role="status" data-state="not-served">
      <PlugZap size={18} aria-hidden="true" />
      <div>
        <strong>{what} is not served by the API yet.</strong>{" "}
        The console reads <code>{route}</code>; this view fills in as soon as the server answers it.
      </div>
    </div>
  );
}

export function ErrorNotice({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="notice" data-tone="bad" role="alert">
      <CircleAlert size={18} aria-hidden="true" />
      <div>
        <strong>The API answered with an error.</strong> {message}
      </div>
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children}
    </div>
  );
}

export function Loading({ rows = 3, label }: { rows?: number; label: string }) {
  return (
    <div className="empty" aria-busy="true" aria-label={label}>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton" style={{ width: `${90 - i * 15}%` }} />
      ))}
    </div>
  );
}
