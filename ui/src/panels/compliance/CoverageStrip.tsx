"use client";

import { StatusChip } from "@/components/StatusChip";
import type { CoverageModel } from "./selectors";

export function CoverageStrip({ coverage }: { coverage: CoverageModel }) {
  return (
    <section className="sp-card" aria-label="Specification coverage">
      <div className="sp-head">
        <h3>Coverage (SC-J1)</h3>
        {coverage.checkStatus && <StatusChip status={coverage.checkStatus} label={`SC-J1: ${coverage.checkStatus}`} />}
      </div>
      <div className="sp-kpi-row">
        {coverage.requirementsChecked !== null && (
          <span className="sp-kpi">checked: {coverage.requirementsChecked}</span>
        )}
        {coverage.requirementsUnchecked !== null && (
          <span className="sp-kpi">unchecked: {coverage.requirementsUnchecked}</span>
        )}
        <span className="sp-kpi">
          REQUIREMENT_UNCHECKED items: {coverage.uncheckedItems.length}
        </span>
      </div>
      {coverage.detail && <p className="note">{coverage.detail}</p>}
      {coverage.skippedReasons.length > 0 && (
        <ul className="plain">
          {coverage.skippedReasons.map((r, i) => (
            <li key={i} className="note">Skipped: {r}</li>
          ))}
        </ul>
      )}
      {coverage.uncheckedItems.length > 0 && (
        <ul className="plain">
          {coverage.uncheckedItems.map((o) => (
            <li key={o.open_item_id}>
              <span className="mono">{o.open_item_id}</span> · {o.question}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
