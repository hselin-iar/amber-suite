"use client";
/**
 * Coverage bar (§P.9): the reviewer findings tallied per emitted type, one stacked bar (visx). A
 * segment or its legend entry filters the challenge list to that type; again clears the filter.
 * Widths are layout only; every count is the number of rows the server emitted with that type.
 */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import type { CoverageSegment, ReviewFindingType } from "./selectors";

const TONE: Partial<Record<ReviewFindingType, string>> = {
  no_challenge_raised: "var(--quiet-soft)",
  review_inconclusive: "var(--warn-soft)",
  reviewer_disagreement: "var(--warn-soft)",
  missing_evidence: "var(--warn-soft)",
  spot_check_selected: "var(--run-soft)",
  instruction_text_quoted: "var(--run-soft)",
};
const FLAGGED = "var(--bad-soft)";

export function CoverageBar({
  segments,
  targets,
  filter,
  onFilter,
  width = 640,
  height = 18,
}: {
  segments: CoverageSegment[];
  /** Target finding ids the reviewer was asked about, as the findings name them. */
  targets: number;
  filter: ReviewFindingType | null;
  onFilter: (type: ReviewFindingType | null) => void;
  width?: number;
  height?: number;
}) {
  if (segments.length === 0) return null;
  const total = segments.reduce((n, s) => n + s.count, 0);
  const x = scaleLinear<number>({ domain: [0, total], range: [0, width] });
  const starts = segments.map((_, i) => segments.slice(0, i).reduce((n, s) => n + s.count, 0));
  const toggle = (t: ReviewFindingType) => onFilter(filter === t ? null : t);
  return (
    <div className="rv-coverage" aria-label="Coverage">
      <svg width="100%" viewBox={`0 0 ${width} ${height}`} role="group" aria-label="Reviewer findings by outcome">
        <Group>
          {segments.map((s, i) => {
            const x0 = x(starts[i]!);
            return (
              <rect
                key={s.type}
                data-type={s.type}
                x={x0}
                y={0}
                width={x(starts[i]! + s.count) - x0}
                height={height}
                fill={TONE[s.type] ?? FLAGGED}
                stroke="var(--rule-strong)"
                opacity={filter && filter !== s.type ? 0.35 : 1}
                onClick={() => toggle(s.type)}
              >
                <title>{`${s.label}: ${s.count}`}</title>
              </rect>
            );
          })}
        </Group>
      </svg>
      <ul className="rv-legend">
        {segments.map((s) => (
          <li key={s.type}>
            <button type="button" className="chip" aria-pressed={filter === s.type} onClick={() => toggle(s.type)}>
              {s.label} <span className="mono">{s.count}</span>
            </button>
          </li>
        ))}
        <li className="note">{targets} target finding{targets === 1 ? "" : "s"} reviewed</li>
        {filter && (
          <li>
            <button type="button" className="chip" onClick={() => onFilter(null)}>
              Show all
            </button>
          </li>
        )}
      </ul>
    </div>
  );
}
