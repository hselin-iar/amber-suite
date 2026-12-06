"use client";
/** Pool strip (visx): linear pool vs quantile average intervals alongside B0 baseline tick. */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { Bar, Line } from "@visx/shape";
import type { LtItemTab } from "./selectors";

export function PoolStrip({ tab }: { tab: LtItemTab }) {
  const maxDays = Math.max(
    10,
    tab.p80Days ?? 0,
    tab.baselineB0Days ?? 0,
    ...tab.pools.map((p) => p.p80Days ?? 0),
  );
  const x = scaleLinear({ domain: [0, maxDays * 1.15], range: [0, 360] });
  const bars =
    tab.pools.length > 0
      ? tab.pools
      : tab.p50Days !== null && tab.p80Days !== null
        ? [
            {
              method: tab.poolMethod ?? "linear_pool",
              p10Days: tab.p10Days ?? tab.p50Days,
              p50Days: tab.p50Days,
              p80Days: tab.p80Days,
              released: true,
            },
          ]
        : [];

  if (bars.length === 0) {
    return <div className="empty">No pool interval recorded.</div>;
  }

  return (
    <figure className="card" data-testid="lt-pool-strip">
      <figcaption>Pool Method Strip (P10 to P80 days; solid = released)</figcaption>
      <svg width={540} height={bars.length * 30 + 28} role="img" aria-label="Pool method comparison">
        <Group left={150} top={12}>
          {bars.map((pool, i) => {
            const y = i * 30;
            const lo = x(pool.p10Days ?? pool.p50Days ?? 0);
            const hi = x(pool.p80Days ?? pool.p50Days ?? 0);
            const med = x(pool.p50Days ?? 0);
            return (
              <g key={pool.method} data-testid={`pool-${pool.method}`}>
                <text x={-144} y={y + 13} fontSize={11} fill="#334155">
                  {pool.method} {pool.released ? "(released)" : ""}
                </text>
                <Bar
                  x={lo}
                  y={y + 3}
                  width={Math.max(4, hi - lo)}
                  height={14}
                  fill={pool.released ? "#1c5870" : "#e2e8f0"}
                  stroke="#1c5870"
                  rx={2}
                />
                <Line from={{ x: med, y: y + 2 }} to={{ x: med, y: y + 18 }} stroke="#f8fafc" strokeWidth={2} />
              </g>
            );
          })}
          {tab.baselineB0Days !== null && (
            <g aria-label={`B0 baseline ${tab.baselineB0Days} days`}>
              <Line
                from={{ x: x(tab.baselineB0Days), y: 0 }}
                to={{ x: x(tab.baselineB0Days), y: bars.length * 30 }}
                stroke="#b45309"
                strokeWidth={2}
                strokeDasharray="4 2"
              />
            </g>
          )}
        </Group>
      </svg>
    </figure>
  );
}
