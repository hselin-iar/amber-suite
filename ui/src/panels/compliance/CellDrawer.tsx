"use client";

import { FileSearch, X } from "lucide-react";
import { useState } from "react";
import { EvidenceViewer } from "@/components/EvidenceViewer";
import { StatusChip } from "@/components/StatusChip";
import type { Evidence } from "@/contract";
import { documentFileUrl } from "@/lib/api";
import type { VerdictCellModel } from "./selectors";

export interface CellDrawerProps {
  cell: VerdictCellModel | null;
  evidenceHref: (evidenceId: string, findingId?: string) => string | null;
  onClose: () => void;
}

function formatCond(cond: Record<string, unknown> | null | undefined): string {
  if (!cond) return "none";
  const parts = Object.entries(cond)
    .filter(([, v]) => v !== null && v !== undefined)
    .map(([k, v]) => `${k}=${String(v)}`);
  return parts.length > 0 ? parts.join(", ") : "none";
}

function QuoteCard({
  title,
  items,
  allEvidence,
  activeId,
  onSelect,
  findingId,
  evidenceHref,
}: {
  title: string;
  items: Evidence[];
  allEvidence: Evidence[];
  activeId: string | null;
  onSelect: (id: string) => void;
  findingId: string;
  evidenceHref: (evidenceId: string, findingId?: string) => string | null;
}) {
  return (
    <div className="sp-quote-box">
      <strong>{title}</strong>
      {items.length === 0 ? (
        <span className="note">No citation attached on this side.</span>
      ) : (
        items.map((ev) => {
          const href = evidenceHref(ev.evidence_id, findingId);
          const checks = Object.entries((ev.verifier_log ?? {}) as Record<string, unknown>);
          const pageNo = ev.locator?.page ?? 1;
          const docId = ev.document_id;
          const pageEvidence = docId
            ? allEvidence.filter((e) => e.document_id === docId && (e.locator?.page ?? 1) === pageNo)
            : [ev];
          const selected =
            activeId && pageEvidence.some((e) => e.evidence_id === activeId) ? activeId : ev.evidence_id;
          return (
            <div key={ev.evidence_id} className="stack">
              <div className="sp-head">
                <span className="mono">{ev.document_id ?? "doc"} · p.{pageNo}</span>
                <StatusChip status={ev.verified ? "complete" : "abstained"} label={ev.verified ? "verified" : "unverified"} />
              </div>
              {docId ? (
                <div data-testid={`drawer-viewer-${ev.evidence_id}`}>
                  <EvidenceViewer
                    file={documentFileUrl(docId)}
                    page={pageNo}
                    evidence={pageEvidence}
                    activeId={selected}
                    onSelect={onSelect}
                    width={380}
                  />
                </div>
              ) : (
                <>
                  <blockquote>{ev.quote}</blockquote>
                  <div className="sp-checks-grid">
                    {checks.map(([k, v]) => (
                      <span key={k} className="chip" data-tone={String(v).startsWith("pass") ? "ok" : "quiet"}>
                        {k}: {String(v)}
                      </span>
                    ))}
                  </div>
                </>
              )}
              {href && (
                <a className="btn" href={href}>
                  <FileSearch size={14} aria-hidden="true" /> Open PDF bbox
                </a>
              )}
            </div>
          );
        })
      )}
    </div>
  );
}

export function CellDrawer({ cell, evidenceHref, onClose }: CellDrawerProps) {
  const [activeId, setActiveId] = useState<string | null>(null);
  if (!cell) return null;

  return (
    <aside className="sp-card" aria-label={`Cell detail ${cell.pairKey}`} data-testid="cell-drawer">
      <div className="sp-head">
        <div>
          <h3>
            {cell.requirementId} × {cell.offeredKey}
          </h3>
          <span className="note mono">
            pair {cell.pairKey} · finding {cell.findingId} · comp {cell.computationId}
          </span>
        </div>
        <button type="button" className="btn" onClick={onClose} aria-label="Close cell drawer">
          <X size={14} aria-hidden="true" /> Close
        </button>
      </div>

      <div className="sp-kpi-row">
        <StatusChip status={cell.matrixStatus} label={cell.chipLabel} />
        <StatusChip status={cell.severity} />
        <StatusChip status={cell.freshness} />
        {cell.recomputedCount > 0 && (
          <StatusChip
            status="fresh"
            label={cell.earlyCutoff ? "recomputed (early cutoff)" : "recomputed"}
          />
        )}
        <span className="note">rank {cell.evidenceRank ?? "—"}</span>
        <span className="note">confidence {cell.confidenceBand}</span>
        {cell.valueUnverified && <StatusChip status="warn" label="value unverified" />}
      </div>

      <p>{cell.reason}</p>

      <dl className="kv">
        <dt>required condition</dt>
        <dd className="mono">{formatCond(cell.requiredCondition as Record<string, unknown>)}</dd>
        <dt>offered condition</dt>
        <dd className="mono">{formatCond(cell.offeredCondition as Record<string, unknown> | null)}</dd>
        <dt>precedence rule</dt>
        <dd>{cell.precedenceRule ?? "—"}</dd>
        {cell.declaredRef && (
          <>
            <dt>declared ref</dt>
            <dd className="mono">{cell.declaredRef}</dd>
          </>
        )}
      </dl>

      <div className="sp-split-quotes">
        <QuoteCard
          title="Requirement quote"
          items={cell.requirementEvidence}
          allEvidence={cell.allEvidence}
          activeId={activeId}
          onSelect={setActiveId}
          findingId={cell.findingId}
          evidenceHref={evidenceHref}
        />
        <QuoteCard
          title="Offered claim quote"
          items={cell.offeredEvidence}
          allEvidence={cell.allEvidence}
          activeId={activeId}
          onSelect={setActiveId}
          findingId={cell.findingId}
          evidenceHref={evidenceHref}
        />
      </div>
    </aside>
  );
}
