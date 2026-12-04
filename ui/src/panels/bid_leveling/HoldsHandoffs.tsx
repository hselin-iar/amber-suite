"use client";

import { StatusChip } from "@/components/StatusChip";
import type { BidLevelingPanelModel, RangeBarModel } from "./selectors";

export interface HoldsHandoffsProps {
  bars: RangeBarModel[];
  holdsAndGates: BidLevelingPanelModel["holdsAndGates"];
  handoffs: BidLevelingPanelModel["handoffs"];
  deliveryClaims: BidLevelingPanelModel["deliveryClaims"];
  quoteChecks: BidLevelingPanelModel["quoteChecks"];
  scenarios: BidLevelingPanelModel["scenarios"];
  prequalChips: BidLevelingPanelModel["prequalChips"];
}

export function HoldsHandoffs({
  bars,
  holdsAndGates,
  handoffs,
  deliveryClaims,
  quoteChecks,
  scenarios,
  prequalChips,
}: HoldsHandoffsProps) {
  return (
    <section className="bl-card" aria-label="Holds and handoffs">
      <div className="bl-head">
        <h3>Holds, gates &amp; downstream handoffs</h3>
      </div>

      <div className="bl-row">
        {bars.map((b) => (
          <span key={b.bidderId} className="bl-pill">
            <strong className="mono">{b.bidderId}</strong>
            <StatusChip
              status={b.bidderState === "levelable" ? "complete" : b.bidderState === "provisional" ? "review" : "blocking"}
              label={b.bidderState}
            />
            {b.holds.map((h) => (
              <StatusChip key={h} status="blocking" label={h} />
            ))}
          </span>
        ))}
      </div>

      {holdsAndGates.length > 0 && (
        <div className="bl-row">
          {holdsAndGates.map((g) => (
            <StatusChip
              key={`${g.seq}-${g.ruleId}`}
              status={
                g.effect === "blocked"
                  ? "blocking"
                  : g.effect === "needs_human" || g.effect === "partial"
                    ? "review"
                    : "abstained"
              }
              label={`${g.ruleId}${g.bidderId ? ` (${g.bidderId})` : ""}: ${g.effect}`}
            />
          ))}
        </div>
      )}

      {handoffs.length > 0 && (
        <div className="bl-row">
          {handoffs.map((h) => (
            <span key={h.key} className="bl-pill">
              <StatusChip status={h.state} label={h.state} />
              <span className="mono">{h.reasonCode} → {h.targetSpecialist}</span>
            </span>
          ))}
        </div>
      )}

      {(deliveryClaims.length > 0 || quoteChecks.length > 0 || scenarios.length > 0 || prequalChips.length > 0) && (
        <div className="bl-row">
          {deliveryClaims.map((dc, idx) => (
            <span key={`dc-${idx}`} className="bl-pill mono">
              {dc.bidder_id} delivery: {String(dc.delivery_weeks_low)}–{String(dc.delivery_weeks_high)}w ({dc.delivery_clock_start}, {dc.delivery_firmness})
            </span>
          ))}
          {quoteChecks.map((qc, idx) => (
            <StatusChip key={`qc-${idx}`} status={qc.band_check === "in_band" ? "complete" : "review"} label={`quote: ${qc.band_check}`} />
          ))}
          {scenarios.map((sc, idx) => (
            <StatusChip
              key={`sc-${idx}`}
              status={sc.risk_class === "can_delay_finish" ? "blocking" : sc.risk_class === "watch" ? "review" : "complete"}
              label={`${sc.scenario_label}: ${sc.risk_class}`}
            />
          ))}
          {prequalChips.map((pq, idx) => (
            <span key={`pq-${idx}`} className="bl-pill">
              <strong className="mono">{pq.bidderId}</strong>
              <StatusChip status={pq.screenResult === "criteria_met" ? "complete" : "review"} label={pq.screenResult} />
              {pq.expiry && <span className="note mono">exp {pq.expiry}</span>}
            </span>
          ))}
        </div>
      )}
    </section>
  );
}
