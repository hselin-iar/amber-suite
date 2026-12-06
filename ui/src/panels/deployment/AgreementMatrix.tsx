"use client";
/**
 * Compare: agreement matrix (§P.9): each `agreement_2x2` row's emitted `counts` in a 2x2 grid.
 * A quadrant would open two case traces side by side, but the row carries counts only, no case
 * run ids, so a click shows the not-served notice.
 */
import { useState } from "react";
import { NotServed } from "@/components/Notices";
import type { ParityRow } from "@/contract";
import { words } from "./selectors";

const GRID = [
  ["both_right", "baseline_only"],
  ["candidate_only", "both_wrong"],
] as const;

export function AgreementMatrix({ rows }: { rows: ParityRow[] }) {
  const [picked, setPicked] = useState<string | null>(null);
  return (
    <section className="side-card" data-testid="dp-agreement" aria-label="Agreement matrix">
      <h3>Agreement</h3>
      {rows.length === 0 && <p className="note">No agreement_2x2 row in this result.</p>}
      {rows.map((r) => {
        const key = `${r.specialist}|${r.field_type}`;
        return (
          <table key={key} className="ledger dp-matrix">
            <caption>{r.specialist} · <span className="mono">{r.field_type}</span></caption>
            <thead>
              <tr><th /><th>candidate right</th><th>candidate wrong</th></tr>
            </thead>
            <tbody>
              {GRID.map((line, i) => (
                <tr key={i}>
                  <th>{i === 0 ? "baseline right" : "baseline wrong"}</th>
                  {line.map((cell) => (
                    <td key={cell}>
                      <button type="button" className="btn" onClick={() => setPicked(`${key}|${cell}`)}>
                        {words(cell)} {r.counts?.[cell] ?? "not recorded"}
                      </button>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        );
      })}
      {picked && <NotServed what="Case traces per agreement quadrant (the row has counts, no case run ids)" route="/runs/[id]/trace ×2" />}
    </section>
  );
}
