/**
 * Compare: latency (§P.9, visx): per specialist x scope, cold and warm apart, the emitted
 * `latency_p50_ms` and `latency_p95_ms` rows drawn as a box from p50 to p95 for baseline and
 * candidate. Positions are layout only; the numbers printed are the rows' values as emitted.
 */
import { Group } from "@visx/group";
import { scaleLinear } from "@visx/scale";
import type { ParityRow } from "@/contract";
import { asNumber, shown, words, type LatencyRow } from "./selectors";

const H = 14;

function Box({ y, p50, p95, x, fill, label }: { y: number; p50: number | null; p95: number | null; x: (n: number) => number; fill: string; label: string }) {
  if (p50 === null && p95 === null) return null;
  const a = x(p50 ?? p95 ?? 0);
  const b = x(p95 ?? p50 ?? 0);
  return (
    <rect x={a} y={y} width={Math.max(2, b - a)} height={H} fill={fill} stroke="var(--rule-strong)">
      <title>{label}</title>
    </rect>
  );
}

const side = (r: ParityRow | null, k: "baseline_value" | "candidate_value") => asNumber(r?.[k]);

export function LatencyBoxes({ rows, width = 520 }: { rows: LatencyRow[]; width?: number }) {
  const max = Math.max(1, ...rows.flatMap((r) => [side(r.p95, "baseline_value"), side(r.p95, "candidate_value"), side(r.p50, "baseline_value"), side(r.p50, "candidate_value")].filter((n): n is number => n !== null)));
  const x = scaleLinear<number>({ domain: [0, max], range: [0, width] });
  return (
    <section className="side-card" data-testid="dp-latency" aria-label="Latency">
      <h3>Latency (ms)</h3>
      {rows.length === 0 && <p className="note">No latency row in this result.</p>}
      {rows.map((r) => {
        const title = `${r.specialist} · ${words(r.scope)} · ${r.cold === null ? "cold/warm not recorded" : r.cold ? "cold" : "warm"}`;
        return (
          <figure key={title} className="dp-latency">
            <figcaption>{title}</figcaption>
            <svg width="100%" viewBox={`0 0 ${width} ${2 * H + 6}`} role="img" aria-label={title}>
              <Group>
                <Box y={0} x={x} p50={side(r.p50, "baseline_value")} p95={side(r.p95, "baseline_value")} fill="var(--quiet-soft)" label="baseline p50 to p95" />
                <Box y={H + 6} x={x} p50={side(r.p50, "candidate_value")} p95={side(r.p95, "candidate_value")} fill="var(--run-soft)" label="candidate p50 to p95" />
              </Group>
            </svg>
            <p className="note mono">
              baseline p50 {shown(r.p50?.baseline_value)} · p95 {shown(r.p95?.baseline_value)} — candidate p50 {shown(r.p50?.candidate_value)} · p95 {shown(r.p95?.candidate_value)}
            </p>
          </figure>
        );
      })}
    </section>
  );
}
