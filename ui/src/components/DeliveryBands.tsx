"use client";
/**
 * Delivery vs need-by (visx): per item, the P50→P80 date band the specialist recorded and the
 * need-by date as a tick. Dates are placed on a time axis; nothing is estimated here. Each row
 * links to its evidence or computed provenance.
 */
import { AxisTop } from "@visx/axis";
import { Group } from "@visx/group";
import { scaleTime } from "@visx/scale";
import { Bar, Line } from "@visx/shape";
import Link from "next/link";

export interface DeliveryRow {
  id: string;
  label: string;
  /** ISO dates as recorded (e.g. date_p50_if_start / date_p80_if_start). */
  p50: string;
  p80: string;
  need_by?: string | null;
  href?: string | null;
  /** Shown instead of the band when the specialist withheld the dates. */
  withheld?: string | null;
}

const ROW_H = 30;
const LABEL_W = 200;
const PAD = { top: 28, right: 24, bottom: 12 };
const day = (iso: string) => new Date(`${iso.slice(0, 10)}T00:00:00Z`);

export function DeliveryBands({ rows, width = 760 }: { rows: DeliveryRow[]; width?: number }) {
  if (rows.length === 0) return <div className="empty">No delivery dates recorded.</div>;
  const dates = rows.flatMap((r) => (r.withheld ? [] : [r.p50, r.p80, r.need_by ?? r.p50])).map(day);
  const min = new Date(Math.min(...dates.map(Number)));
  const max = new Date(Math.max(...dates.map(Number)));
  const innerW = width - LABEL_W - PAD.right;
  const x = scaleTime({ domain: [min, max], range: [0, innerW], nice: true });
  const height = PAD.top + rows.length * ROW_H + PAD.bottom;
  return (
    <figure className="bands">
      <svg width={width} height={height} role="img" aria-label="Delivery bands against need-by dates">
        <Group left={LABEL_W} top={PAD.top}>
          <AxisTop scale={x} numTicks={6} stroke="#93b0b8" tickStroke="#93b0b8"
            tickLabelProps={{ fill: "#4a5652", fontSize: 11, textAnchor: "middle" }} />
          {rows.map((r, i) => {
            const y = i * ROW_H + 8;
            return (
              <g key={r.id} data-testid={`band-${r.id}`}>
                {r.withheld ? (
                  <text x={0} y={y + 10} fontSize={12} fill="#66726e">{r.withheld}</text>
                ) : (
                  <>
                    <Bar x={x(day(r.p50))} y={y} width={Math.max(2, x(day(r.p80)) - x(day(r.p50)))} height={14}
                      fill="#dcebf0" stroke="#1c5870" rx={2} />
                    <Line from={{ x: x(day(r.p50)), y }} to={{ x: x(day(r.p50)), y: y + 14 }} stroke="#1c5870" strokeWidth={2} />
                  </>
                )}
                {r.need_by && (
                  <g aria-label={`need-by ${r.need_by}`}>
                    <Line from={{ x: x(day(r.need_by)), y: y - 4 }} to={{ x: x(day(r.need_by)), y: y + 18 }}
                      stroke="#c2412a" strokeWidth={2} strokeDasharray="3 2" />
                  </g>
                )}
              </g>
            );
          })}
        </Group>
      </svg>
      <ul className="bands-labels" style={{ width: LABEL_W, top: PAD.top }}>
        {rows.map((r) => (
          <li key={r.id} style={{ height: ROW_H }}>
            {r.href ? <Link href={r.href}>{r.label}</Link> : r.label}
          </li>
        ))}
      </ul>
      <figcaption className="note">
        Band: P50 to P80 as recorded · dashed vermilion tick: need-by
      </figcaption>
    </figure>
  );
}
