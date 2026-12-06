/** Duplicate pair comparison view for possible_duplicate findings. */
import { StatusChip } from "@/components/StatusChip";
import type { VdDuplicatePairView } from "./selectors";

export function DuplicatePairView({ pairs }: { pairs: VdDuplicatePairView[] }) {
  if (pairs.length === 0) return null;
  return (
    <section className="card" data-testid="vd-duplicate-pairs">
      <h4>Possible Duplicate Pairs</h4>
      {pairs.map((p) => (
        <div key={p.findingId} className="card" data-testid={`vd-pair-${p.findingId}`}>
          <div className="row">
            <strong>
              {p.aName} vs {p.bName}
            </strong>
            {p.band && <StatusChip status="review" label={p.band} />}
          </div>
          <div className="meta-row">
            {p.score !== null && <span>Name score: {p.score} | </span>}
            {p.splinkProbability !== null && <span>Splink p: {p.splinkProbability} | </span>}
            <span>Shared: {p.sharedFields.join(", ") || "none"} | </span>
            <span>Contradicting: {p.contradictingFields.join(", ") || "none"}</span>
          </div>
        </div>
      ))}
    </section>
  );
}
