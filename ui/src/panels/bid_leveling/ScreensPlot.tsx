"use client";

import { scaleLinear } from "@visx/scale";
import { StatusChip } from "@/components/StatusChip";
import type { PriceScreenPoint } from "./selectors";

export function ScreensPlot({ screens }: { screens: PriceScreenPoint[] }) {
  const maxAbs = Math.max(25, ...screens.map((s) => Math.abs(s.distancePct ?? 0)));
  const xScale = scaleLinear<number>({ domain: [-maxAbs, maxAbs], range: [30, 390] });
  const zeroX = xScale(0);

  return (
    <section className="bl-card" aria-label="Price screens plot">
      <div className="bl-head">
        <h3>Statistical price screens</h3>
        <span className="note">Distances vs benchmark; sample size n always shown</span>
      </div>

      {screens.length === 0 ? (
        <p className="note">No price screens run.</p>
      ) : (
        <div className="stack">
          <svg
            width="420"
            height={Math.max(54, screens.length * 24 + 16)}
            role="img"
            aria-label="Price screen distance plot"
          >
            <line x1={zeroX} y1="6" x2={zeroX} y2={Math.max(46, screens.length * 24 + 8)} stroke="#93b0b8" strokeDasharray="3 3" />
            {screens.map((s, idx) => {
              const y = idx * 24 + 18;
              const cx = s.priceHidden || s.distancePct === null ? zeroX : xScale(s.distancePct);
              return (
                <g key={s.findingId}>
                  <text x="6" y={y + 4} fontSize="10" fill="#4a5652">
                    {s.screenId}
                  </text>
                  {!s.priceHidden && s.distancePct !== null && (
                    <circle
                      cx={cx}
                      cy={y}
                      r="5"
                      fill={s.fired ? "#c2412a" : "#1c5870"}
                    />
                  )}
                </g>
              );
            })}
          </svg>

          <div className="bl-row">
            {screens.map((s) => (
              <span key={s.findingId} className="bl-pill">
                <span className="mono">{s.screenId}</span>
                <span className="mono">{s.bidderId}</span>
                <StatusChip status={s.fired ? "review" : "quiet"} label={s.fired ? "flagged" : "in band"} />
                <span className="note mono">
                  {s.priceHidden ? "price hidden" : `${s.distancePct ?? "—"}%`} · n={s.benchmarkN} ({s.benchmarkKind})
                </span>
              </span>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
