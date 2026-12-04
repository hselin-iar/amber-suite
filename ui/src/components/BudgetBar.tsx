/** What is left of a budget against its cap, as recorded (`budget_remaining`, `budget_max`). */
export function BudgetBar({
  label,
  remaining,
  max,
}: {
  label: string;
  remaining: number | null | undefined;
  max: number | null | undefined;
}) {
  // a remaining value above the cap belongs to another cap: show the value, not a false bar
  const known = typeof remaining === "number" && typeof max === "number" && max > 0 && remaining <= max;
  const fmt = (v: number) => v.toLocaleString("en-US");
  const width = known ? `${Math.max(0, Math.min(100, (remaining / max) * 100))}%` : "0%";
  return (
    <div className="budget">
      <div
        className="budget-track"
        role="meter"
        aria-label={`${label} left`}
        aria-valuemin={0}
        aria-valuemax={known ? max : undefined}
        aria-valuenow={known ? remaining : undefined}
      >
        <div className="budget-left" style={{ width }} />
      </div>
      <div className="budget-label">
        <span>{label}</span>
        <span className="mono">{known
            ? `${fmt(remaining)} / ${fmt(max)} left`
            : typeof remaining === "number"
              ? `${fmt(remaining)} left · cap not recorded`
              : "not reported"}</span>
      </div>
    </div>
  );
}
