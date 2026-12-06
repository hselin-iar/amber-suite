"use client";
/**
 * Live allowlist (§P.9): the `allowlist_entries` of the profile_active payload, read-only. No edit
 * control exists (PD-9): a change is a policy_change decision on the host, never a console action.
 */
import { createColumnHelper, flexRender, tableFeatures, useTable } from "@tanstack/react-table";
import { useMemo } from "react";
import type { AllowEntry } from "@/contract";
import { shown } from "./selectors";

const features = tableFeatures({});

export function AllowlistTable({ entries, kind }: { entries: AllowEntry[]; kind: string | null }) {
  const columns = useMemo(() => {
    const h = createColumnHelper<typeof features, AllowEntry>();
    return h.columns([
      h.accessor("entry_id", { header: "entry", cell: (c) => <span className="mono">{c.getValue()}</span> }),
      h.accessor("kind", { header: "kind" }),
      h.accessor((e) => `${e.host}:${e.port}${e.path_prefix ?? ""}`, { id: "dest", header: "host:port", cell: (c) => <span className="mono">{c.getValue()}</span> }),
      h.accessor("max_class", { header: "max class" }),
      h.accessor((e) => shown(e.expires_at), { id: "expires", header: "expires" }),
      h.accessor("decision_ref", { header: "decision", cell: (c) => <span className="mono">{c.getValue()}</span> }),
    ]);
  }, []);
  const table = useTable({ features, columns, data: entries });
  return (
    <section className="side-card" data-testid="dp-allowlist" aria-label="Allowlist">
      <h3>Allowlist</h3>
      {entries.length === 0 ? (
        <p className="mono">Allowlist: []{kind ? ` (${kind})` : ""}</p>
      ) : (
        <table className="ledger">
          <caption className="sr-only">Allowlist entries, read-only</caption>
          <thead>
            {table.getHeaderGroups().map((g) => (
              <tr key={g.id}>
                {g.headers.map((hd) => <th key={hd.id}>{flexRender(hd.column.columnDef.header, hd.getContext())}</th>)}
              </tr>
            ))}
          </thead>
          <tbody>
            {table.getRowModel().rows.map((r) => (
              <tr key={r.id} data-testid={`dp-allow-${r.original.entry_id}`}>
                {r.getAllCells().map((c) => <td key={c.id}>{flexRender(c.column.columnDef.cell, c.getContext())}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="note">Read-only. Allowlist changes are recorded on the host as policy decisions.</p>
    </section>
  );
}
