"use client";
/** Channel funnel (visx): queried -> fetched -> proposed -> kept -> ranked per source channel. */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { Bar } from "@visx/shape";
import type { VdChannelStatRow } from "./selectors";

export function ChannelFunnel({ stats }: { stats: VdChannelStatRow[] }) {
  if (stats.length === 0) return null;
  const maxQ = Math.max(1, ...stats.map((s) => Math.max(s.queried, s.ranked, 1)));
  const x = scaleLinear({ domain: [0, maxQ], range: [0, 260] });
  return (
    <figure className="card" data-testid="vd-channel-funnel">
      <figcaption>Channel Funnel (terms-restricted or unavailable channels greyed)</figcaption>
      <svg width={520} height={stats.length * 26 + 16} role="img" aria-label="Channel funnel">
        <Group left={160} top={8}>
          {stats.map((s, idx) => {
            const y = idx * 26;
            const muted = s.termsRestricted || s.unavailable;
            return (
              <g key={`${s.channel}-${s.sourceId}-${idx}`}>
                <text x={-152} y={y + 12} fontSize={11} fill="#334155">
                  {s.channel}
                </text>
                <Bar
                  x={0}
                  y={y + 2}
                  width={Math.max(4, x(s.queried))}
                  height={14}
                  rx={2}
                  fill={muted ? "#cbd5e1" : "#1c5870"}
                />
                <text x={x(s.queried) + 6} y={y + 12} fontSize={10} fill="#475569">
                  {s.queried}q → {s.fetched}f → {s.kept}k → {s.ranked}r
                  {s.termsRestricted ? " (TERMS_RESTRICTED)" : s.unavailable ? " (SOURCE_UNAVAILABLE)" : ""}
                </text>
              </g>
            );
          })}
        </Group>
      </svg>
    </figure>
  );
}
