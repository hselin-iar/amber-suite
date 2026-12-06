/** Fetch-receipt & candidate-verification ledger highlighting caught fabrications. */
import { StatusChip } from "@/components/StatusChip";
import type { PdVerificationEventRow } from "./selectors";

export function ReceiptLedger({ rows }: { rows: PdVerificationEventRow[] }) {
  return (
    <section className="card" data-testid="pd-receipt-ledger">
      <h4>Fetch-Receipt & Verification Ledger</h4>
      {rows.length === 0 ? (
        <div className="empty">No candidate verification events recorded.</div>
      ) : (
        <table className="ledger">
          <thead>
            <tr>
              <th>Candidate</th>
              <th>Model Text</th>
              <th>Receipt</th>
              <th>Identity</th>
              <th>Outcome</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.candidateRef}>
                <td>{r.candidateRef}</td>
                <td>{r.modelText}</td>
                <td>{r.receiptId ?? "none"}</td>
                <td>{r.identityStatus}</td>
                <td>
                  {r.released ? (
                    <StatusChip status="complete" label="released" />
                  ) : (
                    <StatusChip status="blocked" label={`caught fabrication (${r.gates.join(", ") || "dropped"})`} />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
