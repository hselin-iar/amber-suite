/** Clickable vendor screen chip displaying screen_result, counts summary, and missing items. */
import { StatusChip } from "@/components/StatusChip";
import type { PqVendorScreenView } from "./selectors";

export function ScreenChip({
  screen,
  active,
  onToggle,
}: {
  screen: PqVendorScreenView;
  active: boolean;
  onToggle: () => void;
}) {
  const tone =
    screen.screenResult === "criteria_met"
      ? "complete"
      : screen.screenResult === "criterion_failed"
        ? "blocked"
        : "review";
  return (
    <button
      type="button"
      className="card"
      aria-pressed={active}
      data-testid={`pq-screen-chip-${screen.companyId}`}
      onClick={onToggle}
    >
      <StatusChip status={tone} label={`${screen.companyId}: ${screen.screenResult}`} />
      <span> ({screen.countsSummary})</span>
      {screen.missingItems.length > 0 && (
        <span className="note"> · missing: {screen.missingItems.join(", ")}</span>
      )}
    </button>
  );
}
