"use client";

import { scaleLinear } from "@visx/scale";
import type { OrderingStatementPayload } from "@/contract";
import { StatusChip } from "@/components/StatusChip";
import type { RangeBarModel } from "./selectors";

export interface RangeBarsProps {
  bars: RangeBarModel[];
  ordering: OrderingStatementPayload | null;
  selectedComputationId: string | null;
  onSelectComputation: (computationId: string) => void;
}

export function RangeBars({
  bars,
  ordering,
  selectedComputationId,
  onSelectComputation,
}: RangeBarsProps) {
  const maxVal = Math.max(
    1,
    ...bars.map((b) => (b.leveledHighAmount ?? b.leveledLowAmount ?? 0)),
  );
  const pctScale = scaleLinear<number>({ domain: [0, maxVal], range: [0, 100] });

  const leaderPair = ordering?.pairs?.[0] ?? null;

  return (
    <section className="bl-card" aria-label="Leveled ranges">
      <div className="bl-head">
        <h3>Leveled bidder ranges</h3>
        {ordering && (
          <div className="bl-row">
            <StatusChip
              status={
                ordering.ordering === "rank_conditional"
                  ? "complete"
                  : ordering.ordering === "too_close_to_call"
                    ? "review"
                    : "blocking"
              }
              label={ordering.ordering}
            />
            {leaderPair?.separation_margin_amount !== null &&
              leaderPair?.separation_margin_amount !== undefined && (
                <span className="note mono">
                  separation margin: {String(leaderPair.separation_margin_amount)}
                </span>
              )}
          </div>
        )}
      </div>

      {ordering?.statement_priced && <p className="note">{ordering.statement_priced}</p>}

      {bars.length === 0 ? (
        <p className="note">No leveled range totals recorded.</p>
      ) : (
        <div className="stack">
          {bars.map((b) => {
            const basePct = b.basePriceAmount !== null ? pctScale(Math.max(0, b.basePriceAmount)) : 0;
            const statedPct = b.statedAdjustmentAmount !== null ? pctScale(Math.max(0, b.statedAdjustmentAmount)) : 0;
            const estSpan =
              b.estimatedHighAmount !== null && b.estimatedLowAmount !== null
                ? Math.max(0, b.estimatedHighAmount - b.estimatedLowAmount)
                : Math.max(0, b.estimatedHighAmount ?? 0);
            const estPct = pctScale(estSpan);

            return (
              <button
                key={b.findingId}
                type="button"
                className="bl-bar-btn"
                data-testid={`range-bar-${b.bidderId}`}
                data-selected={selectedComputationId === b.computationId}
                onClick={() => onSelectComputation(b.computationId)}
              >
                <div className="bl-head">
                  <div className="bl-row">
                    <strong className="mono">{b.bidderId}</strong>
                    <StatusChip
                      status={b.bidderState === "levelable" ? "complete" : b.bidderState === "provisional" ? "review" : "blocking"}
                      label={b.bidderState}
                    />
                    {b.stale && <StatusChip status="stale" label="stale" />}
                    {b.recomputed && (
                      <StatusChip
                        status="fresh"
                        label={b.earlyCutoff ? "recomputed (early cutoff)" : "recomputed"}
                      />
                    )}
                    {b.unpricedLineCount > 0 && (
                      <StatusChip status="warn" label={`unpriced: ${b.unpricedLineCount}`} />
                    )}
                  </div>
                  <span className="mono">
                    {b.priceHidden
                      ? "price hidden"
                      : `${b.rangeOpen ? "≥ " : ""}${b.leveledLowAmount ?? "—"} .. ${b.leveledHighAmount ?? "—"} ${b.currency}`}
                  </span>
                </div>

                {!b.priceHidden && (
                  <div className="bl-segments" aria-hidden="true">
                    <div className="bl-seg-base" style={{ width: `${basePct}%` }} title="Base price" />
                    <div className="bl-seg-stated" style={{ width: `${statedPct}%` }} title="Stated adjustments" />
                    <div className="bl-seg-est" style={{ width: `${estPct}%` }} title="Estimated range" />
                  </div>
                )}

                {b.plugBases.length > 0 && (
                  <span className="note mono">plug bases: {b.plugBases.join(", ")}</span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}
