/** Repost deduplication graph: groups recorded evidence rows by original_source_key. */
import type { LtEvidenceRowView } from "./selectors";

export function DedupeGraph({
  rows,
  evidenceCountUsed,
}: {
  rows: LtEvidenceRowView[];
  evidenceCountUsed: number | null;
}) {
  const byOriginal = new Map<string, LtEvidenceRowView[]>();
  for (const row of rows) {
    const list = byOriginal.get(row.originalSourceKey) ?? [];
    list.push(row);
    byOriginal.set(row.originalSourceKey, list);
  }
  return (
    <section className="card" data-testid="lt-dedupe-graph">
      <h4>
        Repost Deduplication ({evidenceCountUsed ?? rows.filter((r) => r.included).length} independent used)
      </h4>
      {byOriginal.size === 0 ? (
        <div className="empty">No repost clusters recorded.</div>
      ) : (
        <ul className="dedupe-list">
          {Array.from(byOriginal.entries()).map(([orig, members]) => (
            <li key={orig} data-testid={`dedupe-cluster-${orig}`}>
              <strong>{orig}</strong>
              {" <- "}
              {members.map((m) => `${m.rowId} (${m.publisher})`).join(", ")}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
