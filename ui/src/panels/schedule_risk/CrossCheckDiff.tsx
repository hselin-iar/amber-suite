"use client";

import { useMemo } from "react";
import { createColumnHelper, flexRender, tableFeatures, useTable } from "@tanstack/react-table";
import { StatusChip } from "@/components/StatusChip";
import type { CrossCheckRowModel } from "./selectors";

const features = tableFeatures({});

export function CrossCheckDiff({ rows }: { rows: CrossCheckRowModel[] }) {
  const columns = useMemo(() => {
    const h = createColumnHelper<typeof features, CrossCheckRowModel>();
    return h.columns([
      h.accessor("reference", {
        header: "Reference",
        cell: (c) => <span className="mono">{c.getValue()}</span>,
      }),
      h.accessor("source", { header: "Origin" }),
      h.accessor("comparedCount", {
        header: "Compared",
        cell: (c) => <span className="num mono">{c.getValue() ?? "—"}</span>,
      }),
      h.accessor("maxAbsDiffWd", {
        header: "Max diff (wd)",
        cell: (c) => {
          const diff = c.getValue();
          return <StatusChip status={diff === 0 ? "complete" : "review"} label={`${diff} wd`} />;
        },
      }),
      h.accessor("mismatchedCount", {
        header: "Mismatches",
        cell: (c) => {
          const r = c.row.original;
          return (
            <span className="mono">
              {r.mismatchedCount}
              {r.mismatchedActivityRefs.length > 0 ? ` (${r.mismatchedActivityRefs.join(", ")})` : ""}
            </span>
          );
        },
      }),
      h.accessor("computationId", {
        header: "Provenance",
        cell: (c) => <span className="mono">{c.getValue()}</span>,
      }),
    ]);
  }, []);

  const table = useTable({ features, columns, data: rows });

  return (
    <section className="sr-card" aria-label="CPM cross check">
      <div className="sr-head">
        <h3>CPM cross-check</h3>
        <span className="note">Our CPM vs MPXJ / file dates</span>
      </div>
      {rows.length === 0 ? (
        <p className="note">No CPM cross-check results recorded.</p>
      ) : (
        <div className="ledger-scroll">
          <table className="ledger">
            <thead>
              {table.getHeaderGroups().map((hg) => (
                <tr key={hg.id}>
                  {hg.headers.map((h) => (
                    <th key={h.id}>
                      {flexRender(h.column.columnDef.header, h.getContext())}
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody>
              {table.getRowModel().rows.map((row) => (
                <tr key={row.id}>
                  {row.getAllCells().map((cell) => (
                    <td key={cell.id}>
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
