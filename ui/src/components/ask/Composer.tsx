"use client";
/**
 * The Ask Amber composer: one large input, documents attached from the package the API already
 * holds, and the route the console's stand-in router picked, shown and editable before sending.
 * Display and local UI state only; the page owns routing, the request and the call.
 */
import { ArrowUp, Check, FileText, Paperclip, Route, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import type { PackageDocument } from "@/lib/api";
import type { RouteOutcome, Size } from "@/lib/ask-router";
import type { ServedRoute } from "@/lib/served-routes";
import { specialistLabel, specialistPaint, toolShort } from "@/lib/specialists";

export interface ComposerProps {
  value: string;
  onChange: (v: string) => void;
  documents: PackageDocument[] | null;
  /** why there is no document list (route not served, error), when `documents` is null */
  documentsNote: string | null;
  attached: string[];
  onToggleDocument: (id: string) => void;
  routes: ServedRoute[] | null;
  routesNote: string | null;
  /** the stand-in's pick for the current words (null while there are none) */
  outcome: RouteOutcome | null;
  /** the route and size that will be sent (the pick, or the handler's override) */
  route: ServedRoute | null;
  size: Size;
  overridden: boolean;
  onRoute: (path: string | null) => void;
  onSize: (s: Size) => void;
  onSend: () => void;
  sending: boolean;
  /** what blocks sending, said in words; null when it can be sent */
  blocked: string | null;
  compact?: boolean;
}

export function routeTitle(r: ServedRoute): string {
  return r.kind === "suite" ? `Plan: ${toolShort(r.name).replace(/_/g, " ")}` : specialistLabel(r.specialist);
}

export function Composer(p: ComposerProps) {
  const [picking, setPicking] = useState(false);
  const ta = useRef<HTMLTextAreaElement>(null);
  const pickerId = useId();
  const hintId = useId();

  // grow with the text, up to a cap (keeps the thread in view)
  useEffect(() => {
    const el = ta.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 320)}px`;
  }, [p.value]);

  // the picker closes on Escape or a click outside it
  const wrap = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!picking) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPicking(false); };
    const onDown = (e: PointerEvent) => { if (wrap.current && !wrap.current.contains(e.target as Node)) setPicking(false); };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    return () => { window.removeEventListener("keydown", onKey); window.removeEventListener("pointerdown", onDown); };
  }, [picking]);

  const docTitle = (id: string) => p.documents?.find((d) => d.document_id === id)?.title ?? id;

  return (
    <form
      className="composer"
      data-compact={p.compact || undefined}
      aria-label="Ask Amber"
      onSubmit={(e) => {
        e.preventDefault();
        if (!p.blocked && !p.sending) { setPicking(false); p.onSend(); }
      }}
    >
      {p.attached.length > 0 && (
        <ul className="composer-docs" aria-label="Attached documents">
          {p.attached.map((id) => (
            <li key={id} className="doc-chip">
              <FileText size={13} aria-hidden="true" />
              <span className="mono">{id}</span>
              <span className="doc-chip-title">{docTitle(id)}</span>
              <button type="button" className="doc-chip-x" onClick={() => p.onToggleDocument(id)} aria-label={`Detach ${id}`}>
                <X size={12} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <label className="sr-only" htmlFor="ask-input">Ask the specialists</label>
      <textarea
        id="ask-input"
        ref={ta}
        className="composer-input"
        rows={p.compact ? 2 : 3}
        value={p.value}
        placeholder="Ask the specialists about this package, for example: level the bids and check delivery risk"
        aria-describedby={hintId}
        onChange={(e) => p.onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            if (!p.blocked && !p.sending) { setPicking(false); p.onSend(); }
          }
        }}
      />

      <div className="composer-bar">
        <div className="composer-attach" ref={wrap}>
          <button
            type="button"
            className="btn btn-quiet"
            aria-expanded={picking}
            aria-controls={pickerId}
            onClick={() => setPicking((v) => !v)}
            disabled={!p.documents}
            title={p.documentsNote ?? undefined}
          >
            <Paperclip size={15} aria-hidden="true" /> Attach from this package
          </button>
          {picking && p.documents && (
            <div className="doc-picker" id={pickerId} role="group" aria-label="Documents in this package">
              <ul>
                {p.documents.map((d) => {
                  const on = p.attached.includes(d.document_id);
                  return (
                    <li key={d.document_id}>
                      <button type="button" aria-pressed={on} onClick={() => p.onToggleDocument(d.document_id)}>
                        <span className="doc-picker-check" aria-hidden="true">{on ? <Check size={13} /> : null}</span>
                        <span className="mono">{d.document_id}</span>
                        <span className="doc-picker-title">{d.title}</span>
                        <span className="doc-picker-src">{d.source}{d.original ? " · original served" : ""}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              <p className="note">Documents the API already holds. There is no upload route; a request can only name these ids.</p>
            </div>
          )}
        </div>

        <div className="composer-route" aria-live="polite">
          <Route size={15} aria-hidden="true" className="composer-route-icon" />
          {p.route ? (
            <span className="route-pill" data-paint={p.route.specialist ? specialistPaint(p.route.specialist) : undefined} data-kind={p.route.kind}>
              <i aria-hidden="true" />
              {routeTitle(p.route)}
            </span>
          ) : (
            <span className="note">{p.routesNote ?? (p.value.trim() ? "no route picked" : "routed when you type")}</span>
          )}
          {p.routes && p.routes.length > 0 && (
            <>
              <label className="sr-only" htmlFor="ask-route">Route</label>
              <select
                id="ask-route"
                className="input composer-select mono"
                value={p.overridden ? (p.route?.path ?? "") : ""}
                onChange={(e) => p.onRoute(e.target.value || null)}
              >
                <option value="">{p.outcome?.ok ? `auto: ${p.outcome.choice.route.name}` : "auto"}</option>
                {p.routes.map((r) => (
                  <option key={r.path} value={r.path}>{r.name}</option>
                ))}
              </select>
              <label className="sr-only" htmlFor="ask-size">Size</label>
              <select id="ask-size" className="input composer-select" value={p.size} onChange={(e) => p.onSize(e.target.value as Size)}>
                <option value="small">small</option>
                <option value="medium">medium</option>
                <option value="large">large</option>
              </select>
            </>
          )}
        </div>

        <div className="composer-send">
          <span className="composer-kbd" aria-hidden="true"><kbd>⌘</kbd><kbd>↵</kbd></span>
          <button type="submit" className="btn" data-variant="primary" disabled={Boolean(p.blocked) || p.sending} aria-busy={p.sending}>
            <ArrowUp size={15} aria-hidden="true" /> {p.sending ? "Sending" : "Send"}
          </button>
        </div>
      </div>
      <p className="composer-hint" id={hintId}>
        {p.blocked && p.value.trim() ? <strong>{p.blocked} </strong> : null}
        Routing here is a console stand-in (a keyword table, not a model): it picks one route this API publishes and fills the
        structured request. Your words travel only as the request&apos;s label.
      </p>
    </form>
  );
}
