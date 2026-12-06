/**
 * Console primitives for the intelligence view: the situation strip, the confidence gauge, the
 * specialist mark and the run pipeline. All display-only: every value arrives as a prop from a
 * recorded event, folded state or stored envelope; nothing here derives a domain value.
 */
import type { ReactNode } from "react";
import type { Confidence } from "@/contract";
import type { RunState } from "@/lib/reducer";
import { specialistLabel, specialistPaint, toolShort } from "@/lib/specialists";
import { StatusIcon, statusTone, statusWord } from "./StatusChip";
import Link from "next/link";

const SIT =
  "sit flex flex-col gap-1 border-b border-r p-3 text-left [a&]:hover:bg-accent/50";

/* --- situation strip ------------------------------------------------------------------------- */

export interface SitCell {
  id: string;
  label: string;
  value: ReactNode;
  /** small words after the value, e.g. "open" */
  unit?: string;
  sub?: ReactNode;
  /** a status key from StatusChip (icon + word); shown with the cell's tone */
  status?: string;
  statusLabel?: string;
  href?: string;
}

/** One row of readings across the page: the answer to "what needs me, what is running, is anything unsafe". */
export function SitRep({ cells, label }: { cells: SitCell[]; label: string }) {
  return (
    <section className="sitrep grid grid-cols-[repeat(auto-fit,minmax(10rem,1fr))] overflow-hidden rounded-lg border bg-card" aria-label={label}>
      {cells.map((c) => {
        const tone = c.status ? statusTone(c.status) : undefined;
        const body = (
          <>
            <span className="sit-label text-xs text-muted-foreground">{c.label}</span>
            <span className="sit-value flex items-baseline gap-1 text-xl font-semibold tabular-nums">
              {c.value}
              {c.unit && <small className="text-xs font-normal text-muted-foreground">{c.unit}</small>}
            </span>
            {c.status && (
              <span className="sit-status inline-flex items-center gap-1 text-xs text-[var(--tone)]" data-tone={tone}>
                <StatusIcon status={c.status} size={13} strokeWidth={2.25} aria-hidden="true" />
                {c.statusLabel ?? statusWord(c.status)}
              </span>
            )}
            {c.sub && <span className="sit-sub text-xs text-muted-foreground">{c.sub}</span>}
          </>
        );
        return c.href ? (
          <Link key={c.id} href={c.href} className={SIT} data-cell={c.id} data-tone={tone}>
            {body}
          </Link>
        ) : (
          <div key={c.id} className={SIT} data-cell={c.id} data-tone={tone}>
            {body}
          </div>
        );
      })}
    </section>
  );
}

/* --- confidence ------------------------------------------------------------------------------- */

const BAND_TICKS = { low: 1, medium: 2, high: 3 } as const;

/**
 * The recorded confidence of a finding: band as three ticks plus the word, never colour. An
 * uncalibrated score is hatched and says so; the recorded method is the tooltip.
 */
export function ConfidenceGauge({ confidence, compact }: { confidence: Confidence; compact?: boolean }) {
  const n = BAND_TICKS[confidence.band] ?? 0;
  const calibrated = confidence.calibration === "measured";
  const value = confidence.value !== undefined && confidence.value !== null ? String(confidence.value) : null;
  const text = `confidence ${confidence.band}, ${confidence.calibration}, ${confidence.kind}${value ? `, ${value}` : ""}`;
  return (
    <span className="gauge inline-flex items-center gap-1.5 text-xs" data-band={confidence.band} data-calibrated={calibrated} title={`${text} · ${confidence.method}`}>
      <span className="gauge-ticks inline-flex gap-0.5" role="img" aria-label={text}>
        {[1, 2, 3].map((i) => (
          <i key={i} data-on={i <= n} className="block h-2.5 w-1 rounded-sm bg-muted data-[on=true]:bg-foreground/70" />
        ))}
      </span>
      <span className="gauge-word">{confidence.band}</span>
      {!compact && value && <span className="gauge-value font-mono text-muted-foreground">{value}</span>}
      {!compact && !calibrated && <span className="gauge-flag text-muted-foreground">uncalibrated</span>}
    </span>
  );
}

/* --- specialists ------------------------------------------------------------------------------ */

/** A painted locate mark and the specialist's name. */
export function SpecialistMark({ id, tool }: { id: string | null | undefined; tool?: string | null }) {
  return (
    <span className="smark inline-flex min-w-0 items-center gap-1.5" data-paint={specialistPaint(id)}>
      <i className="smark-line size-2 shrink-0 rounded-full" style={{ background: `var(--paint-${specialistPaint(id)})` }} aria-hidden="true" />
      <span className="smark-name truncate font-medium">{specialistLabel(id)}</span>
      {tool ? <span className="smark-tool truncate font-mono text-xs text-muted-foreground">{toolShort(tool)}</span> : null}
    </span>
  );
}

/* --- run pipeline ----------------------------------------------------------------------------- */

/** Plan order for display: dependencies first (stable for ties). Layout only. */
function planOrder(state: RunState): string[] {
  const ids = Object.keys(state.nodes);
  const out: string[] = [];
  const seen = new Set<string>();
  const visit = (id: string) => {
    if (seen.has(id)) return;
    seen.add(id);
    for (const d of state.nodes[id]?.depends_on ?? []) if (state.nodes[d]) visit(d);
    out.push(id);
  };
  ids.forEach(visit);
  return out;
}

/** The run's plan as a short painted line per node, chained in dependency order. */
export function PipelineStrip({ state }: { state: RunState }) {
  const order = planOrder(state);
  if (order.length === 0) return <span className="note">no plan recorded yet</span>;
  return (
    <ol className="pipe flex flex-wrap items-center gap-1.5" aria-label="Plan nodes in dependency order">
      {order.map((id, i) => {
        const n = state.nodes[id]!;
        const status = n.status;
        return (
          <li key={id} className="pipe-node flex items-center gap-1.5" data-tone={statusTone(status)} data-paint={specialistPaint(n.specialist)} data-status={status} data-first={i === 0}>
            {i > 0 && <span className="pipe-line h-px w-3 bg-border" aria-hidden="true" />}
            <span className="pipe-label inline-flex items-center gap-1 rounded-md border bg-card px-2 py-0.5 text-xs [&>svg]:text-[var(--tone)]">
              <StatusIcon status={status} size={12} strokeWidth={2.25} aria-hidden="true" />
              <span>{specialistLabel(n.specialist)}</span>
              <span className="sr-only"> {statusWord(status)}</span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
