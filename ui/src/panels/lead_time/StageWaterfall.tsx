"use client";
/** Stage waterfall (visx): stage breakdown summing to P50 with evidence/config source links. */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import { Bar } from "@visx/shape";
import Link from "next/link";
import type { LtStageView } from "./selectors";

export function StageWaterfall({
  stages,
  findingId,
  evidenceHref,
}: {
  stages: LtStageView[];
  findingId: string;
  evidenceHref: (evidenceId: string, findingId?: string) => string | null;
}) {
  if (stages.length === 0) {
    return <div className="empty">No stage breakdown recorded.</div>;
  }
  const total = Math.max(
    1,
    stages.reduce((acc, s) => acc + s.durationDays, 0),
  );
  const x = scaleLinear({ domain: [0, total], range: [0, 320] });
  const bars = stages.reduce<Array<LtStageView & { offset: number }>>((acc, stage) => {
    const offset = acc.length === 0 ? 0 : acc[acc.length - 1]!.offset + acc[acc.length - 1]!.durationDays;
    acc.push({ ...stage, offset });
    return acc;
  }, []);

  return (
    <figure className="card" data-testid="lt-stage-waterfall">
      <figcaption>Stage Waterfall (recorded durations in days)</figcaption>
      <svg width={540} height={bars.length * 26 + 20} role="img" aria-label="Lead time stage waterfall">
        <Group left={140} top={10}>
          {bars.map((s) => {
            const y = bars.indexOf(s) * 26;
            const href = s.evidenceId ? evidenceHref(s.evidenceId, findingId) : null;
            return (
              <g key={`${s.stage}-${s.offset}`}>
                <text x={-134} y={y + 12} fontSize={11} fill="#334155">
                  {s.stage} ({s.durationDays}d)
                </text>
                <Bar x={x(s.offset)} y={y + 2} width={Math.max(4, x(s.durationDays))} height={13} fill="#0284c7" rx={2} />
                <text x={x(s.offset + s.durationDays) + 6} y={y + 12} fontSize={10} fill="#64748b">
                  {s.sourceRef}
                </text>
                {href && (
                  <Link href={href} aria-label={`Stage ${s.stage} evidence`}>
                    <text x={x(s.offset)} y={y + 22} fontSize={9} fill="#1d4ed8">
                      view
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
