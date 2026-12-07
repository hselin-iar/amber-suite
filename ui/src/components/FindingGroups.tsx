"use client";
/** Findings by category: one card per type with its plain sentence; it opens to the exact findings. */
import { ChevronDown, ChevronRight } from "lucide-react";
import { useState, type ReactNode } from "react";
import { groupFindings } from "@/lib/findings";
import type { FindingRow } from "@/lib/run-data";
import { StatusChip } from "./StatusChip";

export function FindingGroups({ rows, children }: { rows: FindingRow[]; children: (rows: FindingRow[]) => ReactNode }) {
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const toggle = (type: string) =>
    setOpen((cur) => {
      const next = new Set(cur);
      if (!next.delete(type)) next.add(type);
      return next;
    });
  return (
    <ul className="fgroups flex flex-col gap-2">
      {groupFindings(rows).map((g) => (
        <li key={g.type} className="rounded-lg border bg-card" data-type={g.type}>
          <button type="button" aria-expanded={open.has(g.type)} onClick={() => toggle(g.type)} className="flex w-full items-start gap-3 p-3 text-left hover:bg-accent/40">
            {open.has(g.type) ? <ChevronDown className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> : <ChevronRight className="mt-0.5 size-4 shrink-0" aria-hidden="true" />}
            <span className="min-w-0 flex-1">
              <span className="flex flex-wrap items-center gap-2 text-sm font-medium">
                {g.title}
                <span className="text-xs font-normal text-muted-foreground">{g.rows.length} finding{g.rows.length === 1 ? "" : "s"}</span>
              </span>
              <span className="mt-1 block text-sm text-muted-foreground">{g.inference}</span>
            </span>
            <StatusChip status={g.severity} />
          </button>
          {open.has(g.type) && <div className="border-t">{children(g.rows)}</div>}
        </li>
      ))}
    </ul>
  );
}
