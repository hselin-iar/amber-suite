/**
 * Reviewer health tile (§P.9): the run's `RV-HEALTH` summary row as the server wrote it (challenge,
 * inconclusive and checker-disagreement rates, cost share) and each reviewer model call's cost
 * estimate. The browser computes none of them.
 */
import type { CheckRun, LlmCallPayload } from "@/contract";

export function ReviewerHealthTile({
  health,
  costs,
}: {
  health: CheckRun | null;
  costs: { call_id: string; cost_estimate: LlmCallPayload["cost_estimate"] }[];
}) {
  return (
    <section className="side-card" aria-label="Reviewer health">
      <h3>Reviewer health</h3>
      {health ? (
        <p data-result={health.result}>{health.message}</p>
      ) : (
        <p className="note">Not recorded on this run (no RV-HEALTH row).</p>
      )}
      <dl className="kv">
        <dt>reviewer model calls</dt>
        <dd>{costs.length}</dd>
        {costs.map((c) => (
          <div key={c.call_id}>
            <dt className="mono">{c.call_id}</dt>
            <dd>{c.cost_estimate === null ? "cost not estimated" : String(c.cost_estimate)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
