"use client";

import { StatusChip } from "@/components/StatusChip";
import type { ProvenanceDetail } from "./selectors";

export interface RangeProvenanceProps {
  detail: ProvenanceDetail | null;
  priceHidden: boolean;
  onClose: () => void;
}

export function RangeProvenance({ detail, priceHidden, onClose }: RangeProvenanceProps) {
  if (!detail) return null;

  return (
    <aside className="bl-card" aria-label="Range provenance" data-testid="range-provenance">
      <div className="bl-head">
        <div>
          <h3>Range provenance · {detail.bidderId}</h3>
          <span className="note mono">computation {detail.computationId}</span>
        </div>
        <button type="button" className="btn" onClick={onClose}>
          Close
        </button>
      </div>

      {detail.adjustments.length === 0 ? (
        <p className="note">No adjustment breakdown linked to this computation.</p>
      ) : (
        <ul className="plain">
          {detail.adjustments.map((a, idx) => (
            <li key={`${a.baseline_line_id}-${idx}`} className="bl-quote-box">
              <div className="bl-head">
                <strong className="mono">{a.baseline_line_id}</strong>
                <div className="bl-row">
                  <StatusChip status="info" label={a.bucket} />
                  {a.plug_basis && <span className="mono">{a.plug_basis}</span>}
                </div>
              </div>
              <span className="mono">
                {priceHidden
                  ? "price hidden"
                  : `${String(a.low_amount ?? "—")} .. ${String(a.high_amount ?? "—")} ${a.currency}`}
              </span>
            </li>
          ))}
        </ul>
      )}

      {detail.evidence.length > 0 && (
        <div className="stack">
          <strong>Computed verifier log &amp; inputs</strong>
          {detail.evidence.map((ev) => (
            <div key={ev.evidence_id} className="bl-quote-box">
              <span className="mono">{ev.evidence_id}</span>
              <span className="note">{ev.quote}</span>
              {ev.verifier_log && (
                <div className="bl-row">
                  {Object.entries(ev.verifier_log).map(([k, v]) => (
                    <span key={k} className="bl-pill mono">
                      {k}: {String(v)}
                    </span>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </aside>
  );
}
