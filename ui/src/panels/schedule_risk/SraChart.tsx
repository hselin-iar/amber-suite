"use client";

import { scaleLinear } from "@visx/scale";
import type { RiskAnalysisPayload } from "@/contract";
import { StatusChip } from "@/components/StatusChip";

export function SraChart({ analyses }: { analyses: RiskAnalysisPayload[] }) {
  if (analyses.length === 0) {
    return (
      <section className="sr-card" aria-label="Schedule risk analysis">
        <h3>SRA finish summary (P50 / P80)</h3>
        <p className="note">No Monte Carlo SRA runs recorded.</p>
      </section>
    );
  }

  return (
    <section className="sr-card" aria-label="Schedule risk analysis">
      <div className="sr-head">
        <h3>SRA finish summary (P50 / P80)</h3>
        <span className="note">P50 and P80 markers only</span>
      </div>
      {analyses.map((a) => {
        const critEntries = Object.entries(a.criticality_index);
        const barScale = scaleLinear<number>({ domain: [0, 1], range: [0, 100] });
        const p50Ms = Date.parse(a.finish_p50_date);
        const p80Ms = Date.parse(a.finish_p80_date);
        const minMs = Number.isFinite(p50Ms) && Number.isFinite(p80Ms) ? Math.min(p50Ms, p80Ms) : 0;
        const maxMs = Number.isFinite(p50Ms) && Number.isFinite(p80Ms) ? Math.max(p50Ms, p80Ms) : 1;
        const xScale = scaleLinear<number>({
          domain: [minMs - 86_400_000, maxMs + 86_400_000],
          range: [20, 340],
        });

        return (
          <div key={a.computation_id} className="sp-quote-box">
            <div className="sr-head">
              <span className="mono">
                {a.scenario_label ?? "Baseline"} · comp {a.computation_id}
              </span>
              <div className="sp-kpi-row">
                <span className="sp-kpi mono">n={a.iterations} · seed {a.seed}</span>
                <span className="sp-kpi mono">ΔP80 {a.sensitivity_delta_p80_wd} wd</span>
                {a.shape_sensitive && <StatusChip status="warn" label="shape sensitive" />}
              </div>
            </div>

            <svg width="360" height="54" role="img" aria-label={`P50 ${a.finish_p50_date}, P80 ${a.finish_p80_date}`}>
              <line x1="20" y1="28" x2="340" y2="28" stroke="#c5d6da" strokeWidth="3" />
              {Number.isFinite(p50Ms) && Number.isFinite(p80Ms) && (
                <>
                  <line x1={xScale(p50Ms)} y1="10" x2={xScale(p50Ms)} y2="44" stroke="#1c5870" strokeWidth="2.5" />
                  <text x={xScale(p50Ms)} y="9" textAnchor="middle" fontSize="10" fill="#1c5870">
                    P50 {a.finish_p50_date}
                  </text>
                  <line x1={xScale(p80Ms)} y1="10" x2={xScale(p80Ms)} y2="44" stroke="#c2412a" strokeWidth="2.5" />
                  <text x={xScale(p80Ms)} y="52" textAnchor="middle" fontSize="10" fill="#c2412a">
                    P80 {a.finish_p80_date}
                  </text>
                </>
              )}
            </svg>

            {critEntries.length > 0 && (
              <div className="sp-bar-list">
                {critEntries.map(([itemId, idxVal]) => {
                  const n = typeof idxVal === "number" ? idxVal : Number(idxVal);
                  return (
                    <div key={itemId} className="sp-bar-row">
                      <span className="mono">{itemId} criticality</span>
                      <div className="sp-bar-track" aria-hidden="true">
                        <div className="sp-bar-fill" style={{ width: `${barScale(Number.isFinite(n) ? n : 0)}%` }} />
                      </div>
                      <span className="num mono">{String(idxVal)}</span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })}
    </section>
  );
}
