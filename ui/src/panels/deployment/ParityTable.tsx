/**
 * Compare: parity table (§P.9) over a `deployment.compare_runs` result. Rows are the
 * `parity_metric` findings' `row`, flagged rows first; a blocking row is red with an icon. The
 * header is the PD-20 banner: the `parity_gap` findings the server marked `pd20_fired` and the open
 * items that cite them. The ParityReport's own `pd20_fired` / `pd20_specialists` /
 * `disclosure_text` are stored as a blob, which no route serves, so they show the not-served notice.
 */
import Link from "next/link";
import { NotServed } from "@/components/Notices";
import type { Envelope } from "@/contract";
import { WordChip } from "./chips";
import { parityLines, pd20Gaps, shown, words } from "./selectors";

const ci = (v: [unknown, unknown] | null) => (v ? `[${String(v[0])}, ${String(v[1])}]` : "not recorded");

export function ParityTable({ envelope }: { envelope: Envelope }) {
  const lines = parityLines(envelope);
  const pd20 = pd20Gaps(envelope);
  return (
    <section className="side-card dp-wide" data-testid="dp-parity" aria-label="Parity table">
      <header data-testid="dp-pd20" className="stack">
        <h3>Parity · <span className="mono">{envelope.result_id}</span></h3>
        {pd20.gaps.length > 0 && (
          <div className="notice" data-tone="bad" role="status">
            <WordChip word="blocking" label="PD-20 fired" />
            <ul>
              {pd20.gaps.map((g) => (
                <li key={g.finding.finding_id}>
                  {g.payload.row.specialist}: {words((g.payload as { gap_kind?: string }).gap_kind)}
                </li>
              ))}
              {pd20.items.map((o) => (
                <li key={o.open_item_id}>
                  Capability decision: <Link href={`/needs-you?item=${encodeURIComponent(o.open_item_id)}`}>{o.open_item_id}</Link>
                </li>
              ))}
            </ul>
          </div>
        )}
        <NotServed what="The parity report (pd20_fired, pd20_specialists, disclosure_text)" route="the report blob of compare_runs (no blob route)" />
      </header>
      {lines.length === 0 ? (
        <p className="note">No parity_metric finding in this result.</p>
      ) : (
        <table className="ledger">
          <thead>
            <tr><th>flag</th><th>specialist</th><th>field type</th><th>metric</th><th>baseline</th><th>candidate</th><th>delta</th><th>delta CI95</th><th>items</th><th>tolerance</th></tr>
          </thead>
          <tbody>
            {lines.map((l) => (
              <tr key={l.findingId} data-testid={`dp-parity-${l.findingId}`} data-flag={l.row.flag}>
                <td><WordChip word={l.row.flag} /></td>
                <td>{l.row.specialist}</td>
                <td className="mono">{l.row.field_type}</td>
                <td>{words(l.row.metric)}{l.gapKind && <span className="note"> ({words(l.gapKind)})</span>}</td>
                <td className="mono">{shown(l.row.baseline_value)}</td>
                <td className="mono">{shown(l.row.candidate_value)}</td>
                <td className="mono">{shown(l.row.delta)}</td>
                <td className="mono">{ci(l.row.delta_ci95)}</td>
                <td>{l.row.n_items}</td>
                <td className="mono">{shown(l.row.tolerance)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
