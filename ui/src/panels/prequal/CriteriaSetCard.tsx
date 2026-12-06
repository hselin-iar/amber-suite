/** Frozen Criteria Set summary card linking criteria build count and hash dependencies. */
export function CriteriaSetCard({
  criteriaBuiltCount,
  dependsOnRefs,
}: {
  criteriaBuiltCount: number;
  dependsOnRefs: string[];
}) {
  return (
    <section className="card" data-testid="pq-criteria-set-card">
      <h4>Frozen Criteria Set</h4>
      <div className="meta-row">
        <span>Built criteria findings: {criteriaBuiltCount}</span>
        {dependsOnRefs.length > 0 && <span> | Dependencies: {dependsOnRefs.join(", ")}</span>}
      </div>
    </section>
  );
}
