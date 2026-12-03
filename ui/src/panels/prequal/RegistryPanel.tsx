/** Registry panel separating exact exclusion hits from possible name matches and missing records. */
import Link from "next/link";
import { StatusChip } from "@/components/StatusChip";
import type { PqRegistryRow } from "./selectors";

export function RegistryPanel({ rows }: { rows: PqRegistryRow[] }) {
  if (rows.length === 0) return null;
  const exact = rows.filter((r) => r.kind === "exclusion_hit");
  const possible = rows.filter((r) => r.kind !== "exclusion_hit");
  return (
    <section className="card" data-testid="pq-registry-panel">
      <h4>Registry Checks (Exact Hits vs Possible Matches)</h4>
      {exact.length > 0 && (
        <div data-testid="pq-registry-exact">
          <h5>Exact Exclusion Hits</h5>
          <ul>
            {exact.map((r) => (
              <li key={r.findingId}>
                <StatusChip status="blocked" label={`${r.companyId} (${r.sourceId})`} />
                <span> {r.statement}</span>
                {r.href && <Link href={r.href}> cite</Link>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {possible.length > 0 && (
        <div data-testid="pq-registry-possible">
          <h5>Possible Matches / Not Found</h5>
          <ul>
            {possible.map((r) => (
              <li key={r.findingId}>
                <StatusChip
                  status="review"
                  label={`${r.companyId} (${r.sourceId}${r.matchScore !== null ? ` · ${r.matchScore}` : ""})`}
                />
                <span> {r.statement}</span>
                {r.href && <Link href={r.href}> cite</Link>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
