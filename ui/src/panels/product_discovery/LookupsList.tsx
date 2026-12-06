/** Lookups list surfacing human_lookup_required items cleanly. */
import type { PdLookupRow } from "./selectors";

export function LookupsList({ lookups }: { lookups: PdLookupRow[] }) {
  if (lookups.length === 0) return null;
  return (
    <section className="card" data-testid="pd-lookups-list">
      <h4>Manual Lookups Required</h4>
      <ul>
        {lookups.map((item, idx) => (
          <li key={`${item.productId}-${item.requirementId}-${idx}`}>
            <strong>[{item.ruleId}]</strong> {item.productId} ({item.sourceId}): {item.what}
          </li>
        ))}
      </ul>
    </section>
  );
}
