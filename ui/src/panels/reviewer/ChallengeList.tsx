"use client";
/**
 * Challenge list (§P.9, default view): one row per reviewer finding, most severe first, as the
 * server emitted it. TanStack Table sorts; TanStack Virtual renders only the rows in view. Status is
 * icon + text; `no_challenge_raised` reads "No challenge raised", never "verified".
 */
import {
  createColumnHelper,
  createSortedRowModel,
  flexRender,
  rowSortingFeature,
  sortFns,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDownUp } from "lucide-react";
import { useMemo, useRef } from "react";
import { StatusChip } from "@/components/StatusChip";
import { DisputeChip, TypeChip, words } from "./chips";
import { severityRank, verdictOf, type ChallengeRow } from "./selectors";

const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns,
});

const ROW = 44;

export function ChallengeList({
  rows,
  selected,
  onSelect,
  height = 480,
}: {
  rows: ChallengeRow[];
  selected: string | null;
  onSelect: (findingId: string) => void;
  height?: number;
}) {
  const parent = useRef<HTMLDivElement>(null);
  const columns = useMemo(() => {
    const h = createColumnHelper<typeof features, ChallengeRow>();
    return h.columns([
      h.accessor((r) => severityRank(r.finding.severity), {
        id: "severity",
        header: "Severity",
        cell: (c) => <StatusChip status={c.row.original.finding.severity} />,
      }),
      h.accessor("label", {
        header: "Outcome",
        cell: (c) => (
          <button type="button" className="rv-row-button" onClick={() => onSelect(c.row.original.finding.finding_id)}>
            <TypeChip type={c.row.original.type} severity={c.row.original.finding.severity} />
          </button>
        ),
      }),
      h.accessor((r) => r.targets.map((t) => t.findingId).join(" "), {
        id: "target",
        header: "Target",
        cell: (c) => {
          const r = c.row.original;
          if (r.targets.length === 0) return <span className="note">no target</span>;
          return (
            <span className="stack">
              <span>
                {words(r.payload.target_specialist)} · {words(r.payload.target_type)}
              </span>
              {r.targets.map((t) => (
                <span key={t.findingId}>
                  <span className="mono">{t.findingId}</span>{" "}
                  <DisputeChip state={t.finding ? (t.finding.dispute_state ?? "none") : null} />
                </span>
              ))}
            </span>
          );
        },
      }),
      h.accessor((r) => r.payload.check_kind ?? "", { id: "check", header: "Check", cell: (c) => words(c.getValue()) }),
      h.accessor((r) => verdictOf(r) ?? "", { id: "verdict", header: "Verdict", cell: (c) => words(c.getValue()) }),
      h.accessor((r) => r.payload.rubric_item ?? "", {
        id: "rubric",
        header: "Rubric item",
        cell: (c) => <span className="mono">{c.getValue() || "not recorded"}</span>,
      }),
      h.accessor((r) => r.payload.lane ?? "", { id: "lane", header: "Lane", cell: (c) => words(c.getValue()) }),
      h.accessor((r) => r.payload.suggested_action ?? "", {
        id: "action",
        header: "Suggested action",
        cell: (c) => words(c.getValue()),
      }),
      h.accessor((r) => r.openItems.map((o) => o.state).join(" "), {
        id: "items",
        header: "Open item",
        cell: (c) => {
          const items = c.row.original.openItems;
          if (items.length === 0) return <span className="note">none</span>;
          return items.map((o) => (
            <span key={o.open_item_id} title={o.open_item_id}>
              {words(o.reason_code)} <StatusChip status={o.state} />
            </span>
          ));
        },
      }),
    ]);
  }, [onSelect]);
  const table = useTable({ features, columns, data: rows });
  const model = table.getRowModel().rows;
  const virtualizer = useVirtualizer({
    count: model.length,
    getScrollElement: () => parent.current,
    estimateSize: () => ROW,
    overscan: 8,
    initialRect: { width: 960, height },
  });

  if (rows.length === 0) return <div className="empty">No reviewer findings in this result.</div>;
  const items = virtualizer.getVirtualItems();
  const before = items[0]?.start ?? 0;
  const after = virtualizer.getTotalSize() - (items.at(-1)?.end ?? 0);
  const span = table.getAllLeafColumns().length;
  return (
    <div className="ledger-scroll rv-list" ref={parent} style={{ maxHeight: height }}>
      <table className="ledger">
        <caption className="sr-only">Reviewer challenges, most severe first</caption>
        <thead>
          {table.getHeaderGroups().map((g) => (
            <tr key={g.id}>
              {g.headers.map((hd) => (
                <th
                  key={hd.id}
                  aria-sort={
                    hd.column.getIsSorted() === "asc" ? "ascending" : hd.column.getIsSorted() === "desc" ? "descending" : "none"
                  }
                >
                  <button type="button" className="th-sort" onClick={hd.column.getToggleSortingHandler()}>
                    {flexRender(hd.column.columnDef.header, hd.getContext())}
                    <ArrowDownUp size={12} aria-hidden="true" />
                  </button>
                </th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody>
          {before > 0 && (
            <tr aria-hidden="true">
              <td colSpan={span} style={{ height: before, padding: 0 }} />
            </tr>
          )}
          {items.map((v) => {
            const r = model[v.index]!;
            const id = r.original.finding.finding_id;
            return (
              <tr
                key={r.id}
                data-testid={`rv-row-${id}`}
                data-type={r.original.type}
                aria-selected={selected === id}
                onClick={() => onSelect(id)}
              >
                {r.getAllCells().map((c) => (
                  <td key={c.id}>{flexRender(c.column.columnDef.cell, c.getContext())}</td>
                ))}
              </tr>
            );
          })}
          {after > 0 && (
            <tr aria-hidden="true">
              <td colSpan={span} style={{ height: after, padding: 0 }} />
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
