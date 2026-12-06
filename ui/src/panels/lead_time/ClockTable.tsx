/** Clock conversion table: recorded phrases -> milestone pair + days added + assumed flag. */
import { StatusChip } from "@/components/StatusChip";
import type { LtConversionView } from "./selectors";

export function ClockTable({ conversions }: { conversions: LtConversionView[] }) {
  if (conversions.length === 0) {
    return <div className="empty">No clock conversions recorded.</div>;
  }
  return (
    <div className="ledger-scroll" data-testid="lt-clock-table">
      <table className="ledger">
        <thead>
          <tr>
            <th>Quote / Row</th>
            <th>Phrase Quote</th>
            <th>From → To</th>
            <th>Days Added</th>
            <th>Basis</th>
          </tr>
        </thead>
        <tbody>
          {conversions.map((c, idx) => (
            <tr key={`${c.quoteId}-${idx}`}>
              <td>{c.quoteId}</td>
              <td>{c.phraseQuote}</td>
              <td>
                {c.fromEvent} → {c.toEvent}
              </td>
              <td>{c.daysAdded}</td>
              <td>{c.assumedRule ? <StatusChip status="partial" label={`assumed (${c.assumedRule})`} /> : "stated"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
