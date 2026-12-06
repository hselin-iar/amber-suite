/** Stated vs recomputed metric strip (EMR / TRIR / DART / financial ratios) with provenance link. */
import Link from "next/link";
import type { PqStatedRecomputedRow } from "./selectors";

export function StatedVsRecomputedStrip({ rows }: { rows: PqStatedRecomputedRow[] }) {
  if (rows.length === 0) return null;
  return (
    <section className="card" data-testid="pq-stated-vs-recomputed">
      <h4>Stated vs Recomputed Metrics</h4>
      <ul>
        {rows.map((r) => (
          <li key={r.findingId}>
            <strong>{r.metric}</strong>: stated {r.statedValue} vs recomputed {r.recomputedValue}
            {r.benchmarkValue && ` (benchmark ${r.benchmarkValue})`}
            {r.tolerance && ` ± ${r.tolerance}`}
            {r.href && <Link href={r.href}> provenance</Link>}
          </li>
        ))}
      </ul>
    </section>
  );
}
