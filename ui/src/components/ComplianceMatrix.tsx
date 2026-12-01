/**
 * Requirement × claim matrix: one row per requirement, one column per submittal (or claim
 * source), each cell the status the compliance specialist recorded, with icon + word and a link
 * to its evidence. The matrix counts nothing and judges nothing.
 */
import Link from "next/link";
import { StatusChip } from "./StatusChip";

export interface MatrixCell {
  status: string;
  label?: string;
  href?: string | null;
}

export interface ComplianceMatrixProps {
  requirements: { id: string; label: string }[];
  columns: { id: string; label: string }[];
  cells: Record<string, Record<string, MatrixCell | undefined> | undefined>;
}

export function ComplianceMatrix({ requirements, columns, cells }: ComplianceMatrixProps) {
  if (requirements.length === 0) return <div className="empty">No requirements recorded.</div>;
  return (
    <div className="ledger-scroll">
      <table className="ledger matrix">
        <thead>
          <tr>
            <th className="station">Requirement</th>
            <th>Text</th>
            {columns.map((c) => (
              <th key={c.id}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {requirements.map((r) => (
            <tr key={r.id}>
              <td className="station">{r.id}</td>
              <td>{r.label}</td>
              {columns.map((c) => {
                const cell = cells[r.id]?.[c.id];
                if (!cell) return <td key={c.id} className="note">not assessed</td>;
                const chip = <StatusChip status={cell.status} label={cell.label} />;
                return (
                  <td key={c.id} data-testid={`cell-${r.id}-${c.id}`}>
                    {cell.href ? <Link href={cell.href} aria-label={`${r.id} × ${c.label}: ${cell.label ?? cell.status}, open evidence`}>{chip}</Link> : chip}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
