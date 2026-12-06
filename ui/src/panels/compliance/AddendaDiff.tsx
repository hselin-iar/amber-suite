"use client";

import { StatusChip } from "@/components/StatusChip";
import type { AddendumDiffItem } from "./selectors";

export function AddendaDiff({ diffs }: { diffs: AddendumDiffItem[] }) {
  return (
    <section className="sp-card" aria-label="Addenda and revision diffs">
      <div className="sp-head">
        <h3>Addenda & revisions</h3>
      </div>
      {diffs.length === 0 ? (
        <p className="note">No addendum modifications or revision diffs recorded.</p>
      ) : (
        <ul className="plain">
          {diffs.map((d) => (
            <li key={d.id}>
              <StatusChip status={d.kind === "delete" ? "bad" : d.kind === "add" ? "ok" : "warn"} label={d.kind} />{" "}
              {d.addendumRef && <span className="mono">[{d.addendumRef}] </span>}
              {d.summary}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
