"use client";
/**
 * Decision stream (§P.9): one row per `egress.decision` event, each mirroring a hash-chained
 * EgressLog row, rendered with TanStack Virtual (hundreds per run). Filters by caller, decision
 * and rule over the values the events carry; a row links to its `seq` and `row_hash` in /audit.
 * A field the event does not carry reads "not in event" (the core payload has five fields).
 */
import { useVirtualizer } from "@tanstack/react-virtual";
import Link from "next/link";
import { useRef } from "react";
import { WordChip } from "./chips";
import { auditRowHref, distinct, filterDecisions, shortHash, type DecisionFilter, type DecisionRow } from "./selectors";

const ROW = 36;
const missing = <span className="note">not in event</span>;

export function DecisionStream({
  rows,
  filter,
  onFilter,
  height = 360,
}: {
  rows: DecisionRow[];
  filter: DecisionFilter;
  onFilter: (f: DecisionFilter) => void;
  height?: number;
}) {
  const parent = useRef<HTMLDivElement>(null);
  const shownRows = filterDecisions(rows, filter);
  const virtualizer = useVirtualizer({
    count: shownRows.length,
    getScrollElement: () => parent.current,
    estimateSize: () => ROW,
    overscan: 10,
    initialRect: { width: 960, height },
  });
  const select = (key: keyof DecisionFilter, label: string, values: string[]) => (
    <label className="field">
      {label}
      <select
        className="input"
        value={filter[key] ?? ""}
        onChange={(e) => onFilter({ ...filter, [key]: e.target.value || undefined })}
      >
        <option value="">all</option>
        {values.map((v) => <option key={v} value={v}>{v}</option>)}
      </select>
    </label>
  );
  const items = virtualizer.getVirtualItems();
  const before = items[0]?.start ?? 0;
  const after = virtualizer.getTotalSize() - (items.at(-1)?.end ?? 0);
  return (
    <section className="side-card dp-wide" data-testid="dp-stream" aria-label="Decision stream">
      <h3>Decision stream</h3>
      <div className="tools dp-filters">
        {select("caller", "Caller", distinct(rows, "caller"))}
        {select("decision", "Decision", distinct(rows, "decision"))}
        {select("rule_id", "Rule", distinct(rows, "rule_id"))}
        {(filter.caller || filter.decision || filter.rule_id) && (
          <button type="button" className="btn" onClick={() => onFilter({})}>Clear filters</button>
        )}
      </div>
      {rows.length === 0 ? (
        <p className="note">No egress.decision events on the runs in view.</p>
      ) : (
        <div className="ledger-scroll" ref={parent} style={{ maxHeight: height }}>
          <table className="ledger">
            <caption className="sr-only">Egress decisions in seq order</caption>
            <thead>
              <tr><th>seq</th><th>decision</th><th>rule</th><th>destination</th><th>caller</th><th>call kind</th><th>data class</th><th>reason</th><th>row hash</th></tr>
            </thead>
            <tbody>
              {before > 0 && <tr aria-hidden="true"><td colSpan={9} style={{ height: before, padding: 0 }} /></tr>}
              {items.map((v) => {
                const r = shownRows[v.index]!;
                return (
                  <tr key={r.eventId} data-testid={`dp-dec-${r.runId}-${r.seq}`}>
                    <td><Link href={auditRowHref(r.runId, r.seq)}>#{r.seq}</Link></td>
                    <td><WordChip word={r.decision} /></td>
                    <td className="mono">{r.rule_id}</td>
                    <td>{r.destination_class}</td>
                    <td>{r.caller ?? missing}</td>
                    <td>{r.call_kind ?? missing}</td>
                    <td>{r.data_class ?? missing}</td>
                    <td>{r.reason_code ?? missing}</td>
                    <td className="mono" title={r.row_hash}>{shortHash(r.row_hash)}</td>
                  </tr>
                );
              })}
              {after > 0 && <tr aria-hidden="true"><td colSpan={9} style={{ height: after, padding: 0 }} /></tr>}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
