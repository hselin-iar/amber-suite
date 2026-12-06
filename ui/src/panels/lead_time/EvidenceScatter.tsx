"use client";
/** Evidence scatter plot (visx): interval bars per recorded evidence row with rank marker and exclusion state. */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { Bar } from "@visx/shape";
import Link from "next/link";
import type { LtEvidenceRowView } from "./selectors";

export function EvidenceScatter({
  rows,
  findingId,
  evidenceHref,
}: {
  rows: LtEvidenceRowView[];
  findingId: string;
  evidenceHref: (evidenceId: string, findingId?: string) => string | null;
}) {
  if (rows.length === 0) {
    return <div className="empty">No evidence rows recorded for scatter plot.</div>;
  }
  const width = 560;
  const maxWeek = Math.max(1, ...rows.map((r) => Math.max(r.highWeeks, r.lowWeeks, 1)));
  const x = scaleLinear({ domain: [0, maxWeek * 1.1], range: [0, 360] });
  const height = rows.length * 28 + 24;

  return (
    <figure className="card" data-testid="lt-evidence-scatter">
      <figcaption>Evidence Scatter (weeks by source rank)</figcaption>
      <svg width={width} height={height} role="img" aria-label="Evidence scatter">
        <Group left={160} top={12}>
          {rows.map((row, idx) => {
            const y = idx * 28;
            const x0 = x(row.lowWeeks);
            const barW = Math.max(6, x(row.highWeeks) - x0);
            const href = row.evidenceId ? evidenceHref(row.evidenceId, findingId) : null;
            return (
              <g key={row.rowId} data-testid={`scatter-${row.rowId}`}>
                <text x={-152} y={y + 12} fontSize={11} fill="#334155">
                  [{row.rank}] {row.publisher.slice(0, 18)}
                </text>
                <Bar
                  x={x0}
                  y={y + 3}
                  width={barW}
                  height={12}
                  rx={3}
                  fill={row.included ? "#0f766e" : "transparent"}
                  stroke={row.included ? "#0f766e" : "#94a3b8"}
                  strokeDasharray={row.included ? undefined : "3 2"}
                >
                  <title>{row.excludedReason ? `Excluded: ${row.excludedReason}` : `${row.lowWeeks}-${row.highWeeks}w`}</title>
                </Bar>
                {href && (
                  <Link href={href} aria-label={`Open evidence for ${row.rowId}`}>
                    <text x={x0 + barW + 6} y={y + 13} fontSize={10} fill="#1d4ed8">
                      cite
                    </text>
                  </Link>
                )}
              </g>
            );
          })}
        </Group>
      </svg>
    </figure>
  );
}
