"use client";

import { scaleLinear } from "@visx/scale";

export interface VerdictBarsProps {
  byVerdict: Record<string, number>;
  openBlocking: number;
  openReview: number;
}

const VERDICT_TONE: Record<string, "ok" | "warn" | "bad" | "quiet"> = {
  compliant: "ok",
  deviation_declared: "warn",
  deviation_undisclosed: "bad",
  conflicting_evidence: "bad",
  missing_evidence: "warn",
  cannot_assess: "quiet",
};

export function VerdictBars({ byVerdict, openBlocking, openReview }: VerdictBarsProps) {
  const entries = Object.entries(byVerdict);
  const max = Math.max(1, ...entries.map(([, n]) => n));
  const widthScale = scaleLinear<number>({ domain: [0, max], range: [0, 100] });

  return (
    <section className="sp-card" aria-label="Verdict counts">
      <div className="sp-head">
        <h3>Verdict breakdown</h3>
        <span className="note">
          open blocking: {openBlocking} · open review: {openReview}
        </span>
      </div>
      {entries.length === 0 ? (
        <p className="note">No submittal summary counts recorded.</p>
      ) : (
        <div className="sp-bar-list">
          {entries.map(([verdict, count]) => (
            <div key={verdict} className="sp-bar-row">
              <span className="mono">{verdict}</span>
              <div className="sp-bar-track" aria-hidden="true">
                <div
                  className="sp-bar-fill"
                  data-tone={VERDICT_TONE[verdict] ?? "quiet"}
                  style={{ width: `${widthScale(count)}%` }}
                />
              </div>
              <span className="num mono">{count}</span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
