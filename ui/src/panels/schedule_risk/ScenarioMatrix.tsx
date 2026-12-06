"use client";

import { useMemo } from "react";
import { createColumnHelper, flexRender, tableFeatures, useTable } from "@tanstack/react-table";
import { StatusChip } from "@/components/StatusChip";
import type { ScenarioRowModel } from "./selectors";

const features = tableFeatures({});

export function ScenarioMatrix({ scenarios }: { scenarios: ScenarioRowModel[] }) {
  const columns = useMemo(() => {
    const h = createColumnHelper<typeof features, ScenarioRowModel>();
    return h.columns([
      h.accessor("scenarioLabel", {
        header: "Bidder / Scenario",
        cell: (c) => <span className="mono">{c.getValue()}</span>,
      }),
      h.accessor("itemId", {
        header: "Item",
        cell: (c) => <span className="mono">{c.getValue()}</span>,
      }),
      h.accessor("riskClass", {
        header: "Class",
        cell: (c) => {
          const rc = c.getValue();
          return (
            <StatusChip
              status={
                rc === "can_delay_finish"
                  ? "blocking"
                  : rc === "watch"
                    ? "review"
                    : rc === "no_impact_current_logic"
                      ? "complete"
                      : "abstained"
              }
              label={rc}
            />
          );
        },
      }),
      h.accessor("claimLowWd", {
        header: "claim low",
        cell: (c) => (
          <span className="num mono">{c.getValue() === null ? "—" : `${c.getValue()} wd`}</span>
        ),
      }),
      h.accessor("claimHighWd", {
        header: "claim high",
        cell: (c) => (
          <span className="num mono">{c.getValue() === null ? "—" : `${c.getValue()} wd`}</span>
        ),
      }),
      h.display({
        id: "clock",
        header: "Clock start",
        cell: (c) => (
          <span className="mono">
            {c.row.original.clockStartUsed}
            {c.row.original.clockVariant ? ` (${c.row.original.clockVariant})` : ""}
          </span>
        ),
      }),
      h.display({
        id: "prequal",
        header: "Prequal (info)",
        cell: (c) => {
          const r = c.row.original;
          if (!r.prequalScreenResult) return <span className="note">—</span>;
          return (
            <span className="sp-kpi-row">
              <StatusChip
                status={
                  r.prequalScreenResult === "criteria_met"
                    ? "complete"
                    : r.prequalScreenResult === "criterion_failed"
                      ? "blocking"
                      : "review"
                }
                label={r.prequalScreenResult}
              />
              {r.prequalValidUntil && <span className="note mono">exp {r.prequalValidUntil}</span>}
            </span>
          );
        },
      }),
    ]);
  }, []);

  const table = useTable({ features, columns, data: scenarios });

  return (
    <section className="sr-card" aria-label="Bidder delivery scenarios">
      <div className="sr-head">
        <h3>Bidder delivery scenarios</h3>
        <span className="note">Finish shifts shown as bid claim low / claim high</span>
      </div>
      {scenarios.length === 0 ? (
        <p className="note">No delivery scenarios run.</p>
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
