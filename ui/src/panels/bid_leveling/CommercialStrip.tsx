"use client";

import { StatusChip } from "@/components/StatusChip";
import type { CommercialChipModel, ValidityChipModel } from "./selectors";

export interface CommercialStripProps {
  commercialRisks: CommercialChipModel[];
  validityCountdowns: ValidityChipModel[];
}

export function CommercialStrip({ commercialRisks, validityCountdowns }: CommercialStripProps) {
  return (
    <section className="bl-card" aria-label="Commercial risk and validity">
      <div className="bl-head">
        <h3>Validity countdown &amp; commercial strip</h3>
        <span className="note">Hover index tags for escalation series title</span>
      </div>

      {validityCountdowns.length === 0 && commercialRisks.length === 0 ? (
        <p className="note">No validity or commercial risk findings recorded.</p>
      ) : (
        <div className="stack">
          {validityCountdowns.length > 0 && (
            <div className="bl-row">
              {validityCountdowns.map((v) => (
                <span key={v.findingId} className="bl-pill">
                  <strong className="mono">{v.bidderId}</strong>
                  <StatusChip
                    status={v.expiredAtAward ? "blocking" : v.warn ? "review" : "complete"}
                    label={
                      v.expiredAtAward
                        ? "expired at award"
                        : `valid ${v.daysAtAsOf ?? "?"}d as-of / ${v.daysAtAward ?? "?"}d award`
                    }
                  />
                </span>
              ))}
            </div>
          )}

          {commercialRisks.length > 0 && (
            <div className="bl-row">
              {commercialRisks.map((c) => (
                <span
                  key={c.findingId}
                  className="bl-pill"
                  title={c.escalationSeriesId ? `series: ${c.escalationSeriesId}` : c.statement}
                >
                  <strong className="mono">{c.bidderId}</strong>
                  <StatusChip status={c.cCode === "C-TERMS" ? "review" : "info"} label={c.cCode} />
                  <span className="mono">
                    {c.priceHidden
                      ? "price hidden"
                      : `${c.exposureLow ?? "—"} / ${c.exposureTrend ?? "—"} / ${c.exposureHigh ?? "—"}`}
                  </span>
                  {c.preliminary && <StatusChip status="warn" label="preliminary" />}
                  {c.proxy && <StatusChip status="warn" label="proxy" />}
                  {c.suspect && <StatusChip status="blocking" label="suspect" />}
                </span>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
