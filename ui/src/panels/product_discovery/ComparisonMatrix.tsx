/** Requirement x Candidate comparison matrix reusing shared ComplianceMatrix. */
import { ComplianceMatrix } from "@/components/ComplianceMatrix";
import type { PdPanelModel } from "./selectors";

export function ComparisonMatrix({ model }: { model: PdPanelModel }) {
  return (
    <section className="card" data-testid="pd-comparison-matrix">
      <h4>Comparison Matrix (ordered by specialist rank_position)</h4>
      <ComplianceMatrix
        requirements={model.requirements.map((r) => ({ id: r.id, label: r.label }))}
        columns={model.candidates.map((c) => ({ id: c.productId, label: `${c.makerEntityText} ${c.model}` }))}
        cells={model.cells}
      />
    </section>
  );
}
