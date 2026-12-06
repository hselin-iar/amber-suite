"use client";

import { useState } from "react";
import type { PanelProps } from "@/panels/types";
import { CommercialStrip } from "./CommercialStrip";
import { HoldsHandoffs } from "./HoldsHandoffs";
import { IsolationMonitor } from "./IsolationMonitor";
import { MatrixGrid } from "./MatrixGrid";
import { RangeBars } from "./RangeBars";
import { RangeProvenance } from "./RangeProvenance";
import { ScreensPlot } from "./ScreensPlot";
import { selectBidLevelingPanel } from "./selectors";
import "./panel.css";

export function LevelingPanel({ envelope, events, state, evidenceHref }: PanelProps) {
  const model = selectBidLevelingPanel(envelope, events, state, evidenceHref);
  const [selectedComputationId, setSelectedComputationId] = useState<string | null>(null);

  const selectedProvenance =
    (selectedComputationId ? model.provenanceByComputation[selectedComputationId] : undefined) ?? null;

  return (
    <div className="bl-panel" data-testid="bid-leveling-panel">
      <HoldsHandoffs
        bars={model.rangeBars}
        holdsAndGates={model.holdsAndGates}
        handoffs={model.handoffs}
        deliveryClaims={model.deliveryClaims}
        quoteChecks={model.quoteChecks}
        scenarios={model.scenarios}
        prequalChips={model.prequalChips}
      />

      <RangeBars
        bars={model.rangeBars}
        ordering={model.ordering}
        selectedComputationId={selectedComputationId}
        onSelectComputation={(id) =>
          setSelectedComputationId(selectedComputationId === id ? null : id)
        }
      />

      <RangeProvenance
        detail={selectedProvenance}
        priceHidden={model.priceHidden}
        onClose={() => setSelectedComputationId(null)}
      />

      <MatrixGrid
        bidders={model.bidders}
        rows={model.gridRows}
        mappingChips={model.mappingChips}
        priceHidden={model.priceHidden}
      />

      <CommercialStrip
        commercialRisks={model.commercialRisks}
        validityCountdowns={model.validityCountdowns}
      />

      <ScreensPlot screens={model.screens} />

      <IsolationMonitor checks={model.isolationChecks} canaryStatus={model.canaryStatus} />
    </div>
  );
}

export default LevelingPanel;
