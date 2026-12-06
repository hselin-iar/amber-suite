/** PQC vendor x criterion grid with hard/restricted markers and missing-item highlight. */
import Link from "next/link";
import { StatusChip } from "@/components/StatusChip";
import type { PqCriterionRow } from "./selectors";

export function PqcGrid({
  rows,
  highlightedCompanyId,
  missingCriteria,
}: {
  rows: PqCriterionRow[];
  highlightedCompanyId: string | null;
  missingCriteria: Set<string>;
}) {
  if (rows.length === 0) {
    return <div className="empty">No criterion results recorded.</div>;
  }
  return (
    <div className="ledger-scroll" data-testid="pq-pqc-grid">
      <table className="ledger">
        <thead>
          <tr>
            <th>Vendor</th>
            <th>PQC / Family</th>
            <th>Criterion</th>
            <th>Status</th>
            <th>Flags</th>
            <th>Evidence</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const highlighted =
              highlightedCompanyId === r.companyId && missingCriteria.has(r.criterionId);
            return (
              <tr key={r.findingId} data-highlighted={highlighted ? "true" : "false"}>
                <td>{r.companyId}</td>
                <td>
                  {r.pqcId} ({r.group})
                </td>
                <td>{r.criterionId}</td>
                <td>
                  <StatusChip
                    status={r.status === "met" ? "complete" : r.status === "not_met" ? "blocked" : "review"}
                    label={r.status}
                  />
                </td>
                <td>
                  {r.hard && <span className="badge">hard </span>}
                  {r.infoOnly && <span className="badge">restricted (info only)</span>}
                </td>
                <td>{r.href ? <Link href={r.href}>Open evidence</Link> : "-"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
