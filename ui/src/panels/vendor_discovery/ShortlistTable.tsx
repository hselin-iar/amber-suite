/** Vendor shortlist table displaying printed sort key, role/identity chips, distance, and tie groups. */
import { StatusChip } from "@/components/StatusChip";
import type { VdShortlistRow } from "./selectors";

export function ShortlistTable({
  rows,
  onSelect,
}: {
  rows: VdShortlistRow[];
  onSelect: (row: VdShortlistRow) => void;
}) {
  if (rows.length === 0) {
    return <div className="empty">No verified shortlist candidates recorded.</div>;
  }
  return (
    <div className="ledger-scroll" data-testid="vd-shortlist-table">
      <table className="ledger">
        <thead>
          <tr>
            <th>Rank</th>
            <th>Company</th>
            <th>Role & Basis</th>
            <th>Identity / Entity</th>
            <th>Sort Key</th>
            <th>Completeness / Distance</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.findingId} data-testid={`vd-row-${r.companyId}`}>
              <td>
                #{r.rank}
                {r.tieGroup && (
                  <div className="note" title="order by id is arbitrary">
                    tie {r.tieGroup} (order by id is arbitrary)
                  </div>
                )}
              </td>
              <td>
                <button type="button" onClick={() => onSelect(r)}>
                  {r.legalName}
                </button>
              </td>
              <td>
                <StatusChip status="info" label={`${r.role} (${r.roleBasis})`} />
              </td>
              <td>
                <StatusChip status="complete" label={r.identityStatus} />
                <span> {r.entityStatus}</span>
              </td>
              <td>{r.sortKeyPrinted}</td>
              <td>
                {r.completenessLabel}
                {r.distanceKm !== null ? ` · ${r.distanceKm} km` : ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
