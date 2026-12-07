"use client";

import { LevelingGrid, type LevelingRow } from "@/components/LevelingGrid";
import { StatusChip } from "@/components/StatusChip";
import type { BidderModel, BidLevelingPanelModel } from "./selectors";

export interface MatrixGridProps {
  bidders: BidderModel[];
  rows: LevelingRow[];
  mappingChips: BidLevelingPanelModel["mappingChips"];
  priceHidden: boolean;
}

const MAPPING_TONE: Record<string, string> = {
  included: "complete",
  excluded: "blocking",
  silent: "abstained",
  conditional: "review",
  alternate: "review",
  priced_differently: "review",
};

export function MatrixGrid({ bidders, rows, mappingChips, priceHidden }: MatrixGridProps) {
  return (
    <section className="bl-card" aria-label="Leveling grid">
      <div className="bl-head">
        <h3>Scope &amp; price leveling grid</h3>
        {priceHidden && <StatusChip status="abstained" label="price hidden (no price_view)" />}
      </div>

      <LevelingGrid bidders={bidders} rows={rows} />

      {mappingChips.length > 0 && (
        <div className="bl-row" aria-label="Line mapping statuses">
          {mappingChips.map((m) => (
            <span key={m.findingId} className="bl-pill">
              <span>
                {rows.find((r) => r.line_id === m.baselineLineId)?.label ?? m.baselineLineId} · {m.bidderId}
              </span>
              <StatusChip status={MAPPING_TONE[m.mappingStatus] ?? "quiet"} label={m.mappingStatus} />
              {m.href && (
                <a href={m.href} className="note">
                  evidence
                </a>
              )}
            </span>
          ))}
        </div>
      )}
    </section>
  );
}
