/** Unmerged confidence badge pair: evidence confidence beside separate interval calibration state. */
import { StatusChip } from "@/components/StatusChip";
import type { LtItemTab } from "./selectors";

export function BadgePair({ tab }: { tab: LtItemTab }) {
  const nText = tab.nComparable !== null ? `n=${tab.nComparable} of 30` : "n=0 of 30";
  const intervalLabel = tab.intervalCalibrated
    ? `interval calibrated (${nText})`
    : `interval uncalibrated (${nText})`;
  return (
    <div className="row" data-testid="lt-badge-pair">
      <StatusChip
        status={tab.confidenceBand === "high" ? "complete" : tab.confidenceBand === "medium" ? "partial" : "review"}
        label={`evidence: ${tab.confidenceBand}`}
      />
      <StatusChip
        status={tab.intervalCalibrated ? "complete" : "review"}
        label={tab.calibrationReason ? `${intervalLabel} — ${tab.calibrationReason}` : intervalLabel}
      />
    </div>
  );
}
