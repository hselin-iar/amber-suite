"use client";
/**
 * Disagreement view (§P.9): reviewer vs checker, order A-B vs B-A, or trial 1 vs trial 2 side by
 * side, with the gates the server fired on that finding. The open item, if any, is answered in the
 * run's inbox (the shared form), linked from here.
 */
import Link from "next/link";
import { words } from "./chips";
import type { DisagreementRow, Side } from "./selectors";

const KIND: Record<DisagreementRow["kind"], string> = {
  checker: "Reviewer and checker disagree",
  order: "Verdict changed with the order",
  trials: "The two trials disagree",
};

function Pane({ side }: { side: Side }) {
  return (
    <div>
      <h4>{side.title}</h4>
      <p>{words(side.verdict)}</p>
      {side.detail && <p className="note mono">{side.detail}</p>}
    </div>
  );
}

export function DisagreementView({ rows, itemHref }: { rows: DisagreementRow[]; itemHref: (openItemId: string) => string }) {
  if (rows.length === 0) return null;
  return (
    <section aria-label="Disagreements">
      <h3>Disagreements</h3>
      {rows.map((d) => (
        <div key={d.row.finding.finding_id} className="rv-pair" data-kind={d.kind} data-testid={`rv-disagree-${d.row.finding.finding_id}`}>
          <p>
            <strong>{KIND[d.kind]}</strong> <span className="note mono">{d.row.finding.finding_id}</span>
          </p>
          <div className="rv-split">
            <Pane side={d.left} />
            <Pane side={d.right} />
          </div>
          {d.gates.map((g, i) => (
            <p key={`${g.rule_id}-${i}`} className="note">
              Gate {g.rule_id}: {words(g.effect)}
            </p>
          ))}
          {d.row.openItems.map((o) => (
            <Link key={o.open_item_id} href={itemHref(o.open_item_id)} className="chip">
              Answer {words(o.reason_code)}
            </Link>
          ))}
        </div>
      ))}
    </section>
  );
}
