"use client";
/** Search funnel (visx): queries -> hits -> fetched -> proposed -> verified -> released (no search URLs/titles). */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { Bar } from "@visx/shape";
import type { PdFunnelStage } from "./selectors";

export function SearchFunnel({ stages }: { stages: PdFunnelStage[] }) {
  const maxVal = Math.max(1, ...stages.map((s) => s.count));
  const x = scaleLinear({ domain: [0, maxVal], range: [0, 320] });
  return (
    <figure className="card" data-testid="pd-search-funnel">
      <figcaption>Search Funnel (PD-S4: query URLs and titles withheld)</figcaption>
      <svg width={500} height={stages.length * 24 + 16} role="img" aria-label="Search funnel">
        <Group left={100} top={8}>
          {stages.map((stage, i) => {
            const y = i * 24;
            return (
              <g key={stage.label}>
                <text x={-92} y={y + 12} fontSize={11} fill="#334155">
                  {stage.label}
                </text>
                <Bar
                  x={0}
                  y={y + 2}
                  width={Math.max(4, x(stage.count))}
                  height={14}
                  rx={2}
                  fill={stage.rejected ? "#94a3b8" : "#1c5870"}
                />
                <text x={x(stage.count) + 8} y={y + 13} fontSize={11} fill="#0f172a">
                  {stage.count}
                </text>
              </g>
            );
          })}
        </Group>
      </svg>
    </figure>
  );
}
