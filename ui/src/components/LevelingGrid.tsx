"use client";
/**
 * The leveling spreadsheet (TanStack Table): one row per scope line, one column per bidder. Each
 * cell shows the value the bid leveling specialist recorded and its basis (stated, estimated,
 * unpriced); a cell with evidence links to it. The grid sorts and displays; the panel that feeds
 * it (Track B) maps finding payloads to cells and computes nothing either.
 */
import {
  createColumnHelper,
  createSortedRowModel,
  flexRender,
  rowSortingFeature,
  sortFns,
  tableFeatures,
  useTable,
} from "@tanstack/react-table";
import { ArrowDownUp } from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";

export type CellBasis = "stated" | "estimated" | "unpriced";

export interface LevelingCell {
  display: string;
  basis: CellBasis;
  href?: string | null;
  note?: string;
}

export interface LevelingRow {
  line_id: string;
  label: string;
  cells: Record<string, LevelingCell | undefined>;
}

export interface LevelingGridProps {
  bidders: { id: string; label: string }[];
  rows: LevelingRow[];
  caption?: string;
}

const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns,
});

const BASIS_MARK: Record<CellBasis, string> = { stated: "S", estimated: "E", unpriced: "U" };

export function LevelingGrid({ bidders, rows, caption = "Leveling grid" }: LevelingGridProps) {
  const columns = useMemo(() => {
    const h = createColumnHelper<typeof features, LevelingRow>();
    return h.columns([
      h.accessor("line_id", {
        header: "Line",
        // An internal line id says nothing to a reader: number the row when its words are known.
        cell: (c) => {
          const id = c.getValue();
          return id.startsWith("bln-") && c.row.original.label !== id ? <span>{c.row.index + 1}</span> : <span className="mono">{id}</span>;
        },
      }),
      h.accessor("label", { header: "Scope" }),
      ...bidders.map((b) =>
        h.accessor((r) => r.cells[b.id]?.display ?? "", {
          id: b.id,
          header: b.label,
          cell: (c) => {
            const cell = c.row.original.cells[b.id];
            if (!cell) return <span className="note">not in bid</span>;
            const body = (
              <>
                <span>{cell.display}</span>{" "}
                <abbr className="basis" data-basis={cell.basis} title={cell.basis}>
                  {BASIS_MARK[cell.basis]}
                </abbr>
              </>
            );
            return cell.href ? (
              <Link href={cell.href} className="cell-link" title={cell.note ?? "Open evidence"}>
                {body}
              </Link>
            ) : (
              <span title={cell.note}>{body}</span>
            );
          },
        }),
      ),
    ]);
  }, [bidders]);
  const table = useTable({ features, columns, data: rows });

  if (rows.length === 0) return <div className="empty">No leveled lines recorded.</div>;
  return (
    <div className="ledger-scroll">
      <table className="ledger">
        <caption className="sr-only">{caption}</caption>
        <thead>
          {table.getHeaderGroups().map((g) => (
            <tr key={g.id}>
              {g.headers.map((hd, i) => (
                <th key={hd.id} className={i === 0 ? "station" : undefined} aria-sort={
                  hd.column.getIsSorted() === "asc" ? "ascending" : hd.column.getIsSorted() === "desc" ? "descending" : "none"
                }>
                  <button type="button" className="th-sort" onClick={hd.column.getToggleSortingHandler()}>
                    {flexRender(hd.column.columnDef.header, hd.getContext())}
                    <ArrowDownUp size={12} aria-hidden="true" />
                  </button>
                </th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody>
          {table.getRowModel().rows.map((r) => (
            <tr key={r.id}>
              {r.getAllCells().map((c, i) => (
                <td key={c.id} className={i === 0 ? "station" : i > 1 ? "num" : undefined}>
                  {flexRender(c.column.columnDef.cell, c.getContext())}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <td colSpan={2 + bidders.length}>S stated · E estimated · U unpriced, as recorded by the specialist</td>
          </tr>
        </tfoot>
      </table>
    </div>
  );
}
