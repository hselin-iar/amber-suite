"use client";
/**
 * The cited page (react-pdf, local worker/cMaps/fonts/wasm under /pdfjs) with every citation's
 * bbox drawn over it, plus the active citation's quote and verifier checks (V1–V5) beside it.
 * The bbox is the evidence locator's, in PDF points with a top-left origin (Locator, L-4); the
 * overlay only scales it to the rendered width. Load this component with `next/dynamic`
 * (`ssr: false`): pdf.js needs the browser.
 */
import "react-pdf/dist/Page/TextLayer.css";
import { ChevronLeft, ChevronRight, CircleCheck, CircleX, Flag } from "lucide-react";
import { Component, useState, type ReactNode } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import type { Evidence } from "@/contract";
import { BboxOverlay } from "./BboxOverlay";
import { StatusChip } from "./StatusChip";

pdfjs.GlobalWorkerOptions.workerSrc = "/pdfjs/pdf.worker.min.mjs";
const PDF_OPTIONS = {
  cMapUrl: "/pdfjs/cmaps/",
  cMapPacked: true,
  standardFontDataUrl: "/pdfjs/standard_fonts/",
  wasmUrl: "/pdfjs/wasm/",
  iccUrl: "/pdfjs/iccs/",
  isEvalSupported: false,
};

/** pdf.js can throw while rendering a file the server does not have (404): show the notice instead */
class PdfBoundary extends Component<{ onError: (message: string) => void; children: ReactNode }, { broken: boolean }> {
  override state = { broken: false };
  static getDerivedStateFromError() {
    return { broken: true };
  }
  override componentDidCatch(error: unknown) {
    this.props.onError(error instanceof Error ? error.message : String(error));
  }
  override render() {
    return this.state.broken ? null : this.props.children;
  }
}

export interface EvidenceViewerProps {
  /** URL of the document's original PDF (same origin). */
  file: string;
  page: number;
  /** The citations to draw on this page (each with a locator). */
  evidence: Evidence[];
  activeId: string | null;
  onSelect: (evidenceId: string) => void;
  /** Previous/next citation of the same finding, possibly on another page. */
  onStep?: (direction: -1 | 1) => void;
  canStep?: { prev: boolean; next: boolean };
  /** Why disputing is unavailable (no `dispute_finding` control yet), or the handler. */
  dispute?: { onDispute: () => void } | { unavailable: string };
  width?: number;
  /** What the citation is cited for (the finding, its confidence): shown above the quote. */
  header?: ReactNode;
  /** Position of the active citation in the finding's chain, e.g. "2 of 3". */
  position?: string;
}

export function EvidenceViewer({
  file,
  page,
  evidence,
  activeId,
  onSelect,
  onStep,
  canStep,
  dispute,
  width = 720,
  header,
  position,
}: EvidenceViewerProps) {
  const [pageWidthPt, setPageWidthPt] = useState<number | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [imageFallback, setImageFallback] = useState(false);
  const [shown, setShown] = useState(`${file}#${page}`);
  if (shown !== `${file}#${page}`) {
    // another document or page: what failed for the last one says nothing about this one
    setShown(`${file}#${page}`);
    setPageWidthPt(null);
    setFailed(null);
    setImageFallback(false);
  }
  const failure = failed;
  const active = evidence.find((e) => e.evidence_id === activeId) ?? evidence[0] ?? null;
  const onPage = evidence.filter((e) => e.locator?.page === page);
  const checks = Object.entries((active?.verifier_log ?? {}) as Record<string, unknown>).map(([k, v]) => {
    // the recorded log reads "pass: quote found at locator"; split verdict from note, never re-judge
    const text = String(v);
    const cut = text.indexOf(":");
    const verdict = (cut > 0 ? text.slice(0, cut) : text).trim().toLowerCase();
    return { id: k, verdict, note: cut > 0 ? text.slice(cut + 1).trim() : "" };
  });

  return (
    <div className="ev">
      <div className="ev-page sheet" style={{ width }}>
        {imageFallback ? (
          <div className="ev-canvas relative" data-testid="evidence-page">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={file} alt={`Evidence page ${page}`} className="block h-auto w-full rounded" />
          </div>
        ) : failure ? (
          <div className="notice" data-tone="bad" role="alert">
            <CircleX size={18} aria-hidden="true" />
            <div>
              <strong>The page could not be opened.</strong> {failure}
            </div>
          </div>
        ) : (
          <PdfBoundary key={file} onError={(m) => { if (m.includes("Invalid PDF")) setImageFallback(true); else setFailed(m); }}>
          <Document
            file={file}
            options={PDF_OPTIONS}
            onLoadError={(e) => {
              if (e.message.includes("Invalid PDF")) setImageFallback(true);
              else setFailed(e.message);
            }}
            loading={<div className="skeleton" style={{ height: width * 1.29 }} />}
          >
            <div className="ev-canvas" data-testid="evidence-page">
              <Page
                pageNumber={page}
                width={width}
                renderAnnotationLayer={false}
                renderTextLayer
                onLoadSuccess={(p) => setPageWidthPt(p.originalWidth)}
                onRenderError={(e) => setFailed(e.message)}
              />
              {pageWidthPt !== null && (
                <BboxOverlay
                  scale={width / pageWidthPt}
                  boxes={onPage.map((e) => ({
                    id: e.evidence_id,
                    bbox: e.locator?.bbox ?? null,
                    label: e.quote,
                    verified: e.verified,
                  }))}
                  activeId={active?.evidence_id ?? null}
                  onSelect={onSelect}
                />
              )}
            </div>
          </Document>
          </PdfBoundary>
        )}
      </div>
      <aside className="ev-side side-card" aria-label="Citation">
        {header}
        <div className="ev-nav">
          <button
            type="button"
            className="btn"
            onClick={() => onStep?.(-1)}
            disabled={!canStep?.prev}
            aria-label="Previous citation"
          >
            <ChevronLeft size={16} aria-hidden="true" />
          </button>
          <span className="ev-pos">
            {position ? <strong>Citation {position}</strong> : <strong>Citation</strong>}
            <span className="mono" title={active?.evidence_id}>{active ? `${active.evidence_id.slice(0, 12)}…` : "none"}</span>
          </span>
          <button
            type="button"
            className="btn"
            onClick={() => onStep?.(1)}
            disabled={!canStep?.next}
            aria-label="Next citation"
          >
            <ChevronRight size={16} aria-hidden="true" />
          </button>
        </div>
        {active ? (
          <>
            <blockquote className="ev-quote">{active.quote}</blockquote>
            <dl className="kv">
              <dt>verified</dt>
              <dd>
                {active.verified ? (
                  <span className="chip" data-tone="ok">
                    <CircleCheck size={13} aria-hidden="true" /> verified
                  </span>
                ) : (
                  <span className="chip" data-tone="bad">
                    <CircleX size={13} aria-hidden="true" /> not verified
                  </span>
                )}
              </dd>
              <dt>document</dt>
              <dd className="mono">{active.document_id}</dd>
              <dt>page · bbox</dt>
              <dd className="mono">
                p{active.locator?.page} · {active.locator?.bbox ? active.locator.bbox.join(", ") : "none"}
              </dd>
              <dt>tier · side</dt>
              <dd>
                {active.tier} · {active.side}
              </dd>
              <dt>version</dt>
              <dd className="mono">{active.document_version_hash}</dd>
            </dl>
            <h3>Verifier checks</h3>
            {checks.length > 0 ? (
              <ul className="ev-checks" data-testid="ev-checks">
                {checks.map((c) => (
                  <li key={c.id}>
                    <span className="mono ev-check-id">{c.id}</span>
                    <StatusChip status={c.verdict === "pass" ? "pass" : c.verdict === "fail" ? "fail" : "skipped"} label={c.verdict} />
                    {c.note && <span className="ev-check-note">{c.note}</span>}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="note">No verifier log recorded on this citation.</p>
            )}
            <h3>Independent re-extraction</h3>
            <p className="note">Not reported on this envelope (the eval re-extraction writes it).</p>
            {dispute &&
              ("onDispute" in dispute ? (
                <button type="button" className="btn" onClick={dispute.onDispute}>
                  <Flag size={14} aria-hidden="true" /> Dispute finding
                </button>
              ) : (
                <p className="unserved">
                  <Flag size={12} aria-hidden="true" /> Dispute: {dispute.unavailable}
                </p>
              ))}
          </>
        ) : (
          <p className="note">This page has no citation.</p>
        )}
      </aside>
    </div>
  );
}

export default EvidenceViewer;
