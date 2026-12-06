/** Substitution clause card pinned above the matrix showing outcome, phase, and evidence link. */
import Link from "next/link";
import { StatusChip } from "@/components/StatusChip";
import type { PdClauseView } from "./selectors";

export function ClauseCard({ clauses }: { clauses: PdClauseView[] }) {
  if (clauses.length === 0) return null;
  return (
    <section className="card" data-testid="pd-clause-card">
      <h4>Specification Substitution Clauses</h4>
      {clauses.map((c) => {
        const blocking = c.outcome === "NOT_PERMITTED" || c.outcome === "SOLE_SOURCE";
        return (
          <div key={c.findingId} className="row" data-testid={`pd-clause-${c.findingId}`}>
            <StatusChip status={blocking ? "blocked" : "review"} label={c.outcome} />
            {c.phase && <span>[{c.phase}]</span>}
            <span>{c.statement}</span>
            {c.href && <Link href={c.href}>Open evidence</Link>}
          </div>
        );
      })}
    </section>
  );
}
