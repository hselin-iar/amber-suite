"use client";
/** Offline vector discovery map (visx, zero external tiles): plots server-computed east_km/north_km offsets. */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { Circle } from "@visx/shape";
import type { VdShortlistRow } from "./selectors";

export function DiscoveryMap({ rows }: { rows: VdShortlistRow[] }) {
  const plotted = rows.filter((r) => r.eastKm !== null && r.northKm !== null);
  const extent = Math.max(
    50,
    ...plotted.map((r) => Math.max(Math.abs(r.eastKm ?? 0), Math.abs(r.northKm ?? 0))),
  );
  const x = scaleLinear({ domain: [-extent, extent], range: [0, 220] });
  const y = scaleLinear({ domain: [extent, -extent], range: [0, 220] });

  return (
    <figure className="card" data-testid="vd-discovery-map">
      <figcaption>Offline Site Offset Map (east/north km)</figcaption>
      <svg width={260} height={260} role="img" aria-label="Vendor site offset map">
        <Group left={20} top={20}>
          <Circle cx={x(0)} cy={y(0)} r={88} fill="#f8fafc" stroke="#cbd5e1" strokeDasharray="3 3" />
          <Circle cx={x(0)} cy={y(0)} r={4} fill="#0f172a" />
          {plotted.map((r) => (
            <Circle
              key={r.companyId}
              cx={x(r.eastKm ?? 0)}
              cy={y(r.northKm ?? 0)}
              r={5}
              fill={r.border ? "#d97706" : "#0f766e"}
            />
          ))}
        </Group>
      </svg>
    </figure>
  );
}
