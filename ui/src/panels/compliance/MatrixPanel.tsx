"use client";

import type { MouseEvent } from "react";
import { ComplianceMatrix, type MatrixCell } from "@/components/ComplianceMatrix";
import type { OfferedColumnModel, RequirementRowModel, VerdictCellModel } from "./selectors";

export interface MatrixPanelProps {
  requirements: RequirementRowModel[];
  columns: OfferedColumnModel[];
  cellsByReqAndCol: Record<string, Record<string, VerdictCellModel>>;
  selectedPairKey: string | null;
  onSelectCell: (cell: VerdictCellModel) => void;
}

export function MatrixPanel({
  requirements,
  columns,
  cellsByReqAndCol,
  selectedPairKey,
  onSelectCell,
}: MatrixPanelProps) {
  if (requirements.length === 0 || columns.length === 0) {
    return (
      <section className="sp-card" aria-label="Compliance matrix">
        <div className="sp-head">
          <h3>Requirements × Submittals matrix</h3>
        </div>
        <p className="note">No requirement/verdict cells recorded on this envelope yet.</p>
      </section>
    );
  }

  const matrixReqs = requirements.map((r) => ({
    id: r.requirementId,
    label: `${r.safetyClass ? "[SAFETY] " : ""}${r.article} · ${r.parameter} (${r.requirementId})`,
  }));

  const matrixCols = columns.map((c) => ({
    id: c.id,
    label: c.label,
  }));

  const matrixCells: Record<string, Record<string, MatrixCell | undefined>> = {};
  const allCells: VerdictCellModel[] = [];

  for (const r of requirements) {
    const row = cellsByReqAndCol[r.requirementId] ?? {};
    const outRow: Record<string, MatrixCell | undefined> = {};
    for (const c of columns) {
      const cell = row[c.id];
      if (!cell) continue;
      allCells.push(cell);
      const staleSuffix =
        cell.freshness === "stale"
          ? " · stale"
          : cell.recomputedCount > 0
            ? " · recomputed"
            : cell.staleCount > 0
              ? " · stale"
              : "";
      outRow[c.id] = {
        status: cell.matrixStatus,
        label: `${cell.chipLabel}${staleSuffix}`,
      };
    }
    matrixCells[r.requirementId] = outRow;
  }

  const handleGridClick = (ev: MouseEvent<HTMLDivElement>) => {
    const target = ev.target as HTMLElement | null;
    const td = target?.closest<HTMLElement>('[data-testid^="cell-"]');
    if (!td) return;
    const testId = td.dataset.testid ?? "";
    for (const cell of allCells) {
      if (testId === `cell-${cell.requirementId}-${cell.offeredKey}`) {
        onSelectCell(cell);
        return;
      }
    }
  };

  return (
    <section className="sp-card" aria-label="Compliance matrix">
      <div className="sp-head">
        <h3>Requirements × Submittals matrix</h3>
        <span className="note">Safety requirements pinned first · select a cell for quotes and checks</span>
      </div>
      <div className="sp-matrix-wrap" onClick={handleGridClick}>
        <ComplianceMatrix requirements={matrixReqs} columns={matrixCols} cells={matrixCells} />
      </div>
      <div className="sp-cell-buttons" role="group" aria-label="Inspect cell">
        {allCells.map((cell) => (
          <button
            key={cell.pairKey}
            type="button"
            className="sp-pill-btn"
            data-active={selectedPairKey === cell.pairKey}
            data-testid={`inspect-${cell.pairKey}`}
            onClick={() => onSelectCell(cell)}
          >
            <span>{cell.requirementId}</span>
            <span>×</span>
            <span>{cell.offeredKey}</span>
            <span>:</span>
            <strong>{cell.chipLabel}</strong>
          </button>
        ))}
      </div>
    </section>
  );
}
