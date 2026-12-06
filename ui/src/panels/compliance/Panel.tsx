"use client";

import { useState } from "react";
import type { PanelProps } from "@/panels/types";
import { StatusChip } from "@/components/StatusChip";
import { AddendaDiff } from "./AddendaDiff";
import { CellDrawer } from "./CellDrawer";
import { CoverageStrip } from "./CoverageStrip";
import { GateRibbon } from "./GateRibbon";
import { MatrixPanel } from "./MatrixPanel";
import { VerdictBars } from "./VerdictBars";
import { selectCompliancePanel, type VerdictCellModel } from "./selectors";
import "./panel.css";

export function CompliancePanel({ envelope, events, state, evidenceHref }: PanelProps) {
  const model = selectCompliancePanel(envelope, events, state);
  const [selectedPairKey, setSelectedPairKey] = useState<string | null>(null);

  const selectedCell: VerdictCellModel | null =
    (selectedPairKey ? model.cellByPairKey[selectedPairKey] : undefined) ?? null;

  const handleSelectRequirement = (reqId: string) => {
    const rowCells = model.cellsByReqAndCol[reqId];
    if (!rowCells) return;
    const first = Object.values(rowCells)[0];
    if (first) setSelectedPairKey(first.pairKey);
  };

  return (
    <div className="sp-panel" data-testid="compliance-panel">
      <div className="sp-kpi-row">
        {model.summary.submittalId && (
          <span className="sp-kpi mono">
            submittal {model.summary.submittalId}
            {model.summary.submittalRevision ? ` rev ${model.summary.submittalRevision}` : ""}
          </span>
        )}
        {model.summary.longLead && <StatusChip status="warn" label="long lead" />}
        {model.checkingRequirementIds.length > 0 && (
          <StatusChip status="running" label={`checking ${model.checkingRequirementIds.length} req`} />
        )}
      </div>

      <VerdictBars
        byVerdict={model.summary.byVerdict}
        openBlocking={model.summary.openBlocking}
        openReview={model.summary.openReview}
      />

      <GateRibbon gates={model.gates} onSelectRequirement={handleSelectRequirement} />

      <CoverageStrip coverage={model.coverage} />

      <MatrixPanel
        requirements={model.requirements}
        columns={model.columns}
        cellsByReqAndCol={model.cellsByReqAndCol}
        selectedPairKey={selectedPairKey}
        onSelectCell={(cell) => setSelectedPairKey(cell.pairKey)}
      />

      <CellDrawer
        cell={selectedCell}
        evidenceHref={evidenceHref}
        onClose={() => setSelectedPairKey(null)}
      />

      {model.conflicts.length > 0 && (
        <section className="sp-card" aria-label="Requirement conflicts">
          <h3>Spec conflicts</h3>
          <ul className="plain">
            {model.conflicts.map((c) => (
              <li key={c.findingId}>
                <StatusChip status={c.safetyClass ? "blocking" : "review"} /> {c.statement}
                {c.precedenceRule && <span className="note"> ({c.precedenceRule})</span>}
              </li>
            ))}
          </ul>
        </section>
      )}

      <AddendaDiff diffs={model.addendaDiffs} />
    </div>
  );
}

export default CompliancePanel;
