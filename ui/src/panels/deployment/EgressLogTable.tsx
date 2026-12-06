"use client";
/**
 * The /audit log view's egress rows: one line per `egress.decision` event (each mirrors a
 * hash-chained EgressLog row) with its `seq` and `row_hash`. The decision stream links here;
 * the linked row is marked `aria-current` and scrolled into view once it has arrived.
 */
import { useEffect } from "react";
import { WordChip } from "./chips";
import type { DecisionRow } from "./selectors";

export function EgressLogTable({ rows, highlight }: { rows: DecisionRow[]; highlight?: { run: string; seq: number } | null }) {
  const arrived = rows.some((r) => highlight?.run === r.runId && highlight.seq === r.seq);
  useEffect(() => {
    if (arrived && highlight) document.getElementById(`egress-${highlight.run}-${highlight.seq}`)?.scrollIntoView({ block: "center" });
  }, [arrived, highlight?.run, highlight?.seq]); // eslint-disable-line react-hooks/exhaustive-deps
  if (rows.length === 0) return <p className="note">No egress.decision events on the runs in view.</p>;
  return (
    <div className="ledger-scroll">
      <table className="ledger" aria-label="EgressLog rows">
        <thead>
          <tr><th className="station">run · seq</th><th>decision</th><th>rule</th><th>destination</th><th>row hash</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const current = highlight?.run === r.runId && highlight.seq === r.seq;
            return (
              <tr key={r.eventId} id={`egress-${r.runId}-${r.seq}`} aria-current={current ? "true" : undefined} data-current={current || undefined}>
                <td className="station mono">{r.runId.slice(0, 12)}…#{r.seq}</td>
                <td><WordChip word={r.decision} /></td>
                <td className="mono">{r.rule_id}</td>
                <td>{r.destination_class}</td>
                <td className="mono dp-hash">{r.row_hash}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
