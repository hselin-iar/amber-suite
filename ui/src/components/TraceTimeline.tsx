"use client";
/**
 * Every event of a run, in seq order, virtualised (TanStack Virtual) so 500+ steps stay
 * responsive. Each row books the event's seq at the station rule, then its kind, actor and what
 * the payload recorded. A row expands to its full payload (prompt and completion text stay in
 * TraceBlobs; the row shows their refs). `finding.emitted` rows link to the steps that produced
 * the finding (the "why" panel).
 */
import { checkStatuses } from "@/lib/checks";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { RunEvent } from "@/contract";

export interface TraceTimelineProps {
  events: RunEvent[];
  /** Highlight and scroll to this seq (deep link `?step=`). */
  selectedSeq?: number | null;
  onSelect?: (event: RunEvent) => void;
  /** Rendered beside a finding.emitted row: a link to the finding's evidence. */
  findingLink?: (findingId: string, findingRef: string) => React.ReactNode;
  height?: number;
  /** Rows rendered beyond the viewport (virtualisation). */
  overscan?: number;
}

type P = Record<string, unknown>;
const s = (v: unknown) => (v === null || v === undefined ? "" : String(v));

/** One line describing what the event recorded (formatting only). */
export function describe(e: RunEvent): string {
  const p = e.payload as P;
  switch (e.kind) {
    case "run.planned":
      return `plan: ${(p.nodes as unknown[]).length} node(s), size ${s(p.size)}`;
    case "run.started":
      return `profile ${s(p.deployment_profile_id)}, ${s(p.mode)} mode`;
    case "run.finished":
      return `status ${s(p.status)}`;
    case "step.started":
      return `${s(p.step_name)} · attempt ${s(p.attempt)}`;
    case "step.finished": {
      const b = (p.budget_remaining ?? {}) as P;
      return `${s(p.step_name)} done · ${s(b.tools)} tools, ${s(b.tokens)} tokens left`;
    }
    case "llm.call":
      return `${s(p.role)} → ${s(p.provider)}/${s(p.model_id)} (${s(p.location)}) · ${s(p.tokens_in)} in / ${s(p.tokens_out)} out · ${s(p.latency_ms)} ms`;
    case "tool.call":
      return `${s(p.tool)} · ${s(p.duration_ms)} ms${p.error ? ` · error ${s(p.error)}` : ""}${p.result_summary ? ` · ${s(p.result_summary)}` : ""}`;
    case "verifier.result": {
      const checks = Object.entries(checkStatuses(p.checks))
        .map(([k, v]) => `${k} ${v}`)
        .join(", ");
      return `claim ${s(p.claim_id)} · ${checks}${Number(p.repair_attempt) > 0 ? ` · repair ${s(p.repair_attempt)}` : ""}`;
    }
    case "gate.fired":
      return `rule ${s(p.rule_id)} → ${s(p.effect)}`;
    case "finding.emitted":
      return `finding ${s(p.finding_id)}`;
    case "finding.stale":
      return `finding ${s(p.finding_id)} ${s(p.freshness_from)} → ${s(p.freshness_to)}`;
    case "finding.recomputed":
      return `finding ${s(p.finding_id)} recomputed${p.early_cutoff ? " (early cutoff: unchanged)" : ""}`;
    case "open_item.created":
      return `open item ${s(p.open_item_id)} · ${s(p.reason_code)} · owner ${s(p.owner_role)}`;
    case "open_item.answered":
      return `open item ${s(p.open_item_id)} answered · decision ${s(p.decision_id)}`;
    case "egress.decision":
      return `${s(p.destination_class)} · ${s(p.decision)} (${s(p.rule_id)})`;
    case "control.requested":
    case "control.applied":
      return `${s(p.command)} (${s(p.command_id)})`;
    case "control.rejected":
      return `${s(p.command)} rejected: ${s(p.reason)}`;
    case "decision.recorded":
      return `decision ${s(p.decision_id)} · ${s(p.kind)}`;
    default:
      if (e.kind.startsWith("handoff.")) {
        return `${s(p.target_specialist)} ${s(p.tool)} · ${s(p.reason_code)} · ${s(p.mode)}`;
      }
      return "";
  }
}

const ROW = 34;

export function TraceTimeline({
  events,
  selectedSeq,
  onSelect,
  findingLink,
  height = 560,
  overscan = 12,
}: TraceTimelineProps) {
  const parent = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState<Set<number>>(new Set());
  const keyToSeq = useMemo(() => {
    const m = new Map<string, number>();
    for (const e of events) {
      const key = (e.payload as P).idempotency_key;
      if (e.kind === "step.started" && typeof key === "string") m.set(key, e.seq);
    }
    return m;
  }, [events]);
  // TanStack Virtual returns fresh functions each render; the compiler skips this hook by design.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer({
    count: events.length,
    getScrollElement: () => parent.current,
    estimateSize: () => ROW,
    overscan,
    initialRect: { width: 960, height },
  });
  const selectedIndex = events.findIndex((e) => e.seq === selectedSeq);
  useEffect(() => {
    if (selectedIndex >= 0) virtualizer.scrollToIndex(selectedIndex, { align: "center" });
  }, [selectedIndex, virtualizer]);

  // Keyboard: ArrowDown/ArrowUp (or j/k) move between rows, ArrowRight/ArrowLeft expand/collapse,
  // Enter on the seq selects the step (deep link). One tab stop per row: the seq link.
  const onKeyDown = (ev: React.KeyboardEvent<HTMLDivElement>) => {
    const target = ev.target as HTMLElement;
    const rowEl = target.closest<HTMLElement>("[data-index]");
    if (!rowEl) return;
    const i = Number(rowEl.dataset.index);
    const step = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 }[ev.key];
    if (step !== undefined) {
      ev.preventDefault();
      const next = Math.max(0, Math.min(events.length - 1, i + step));
      virtualizer.scrollToIndex(next);
      requestAnimationFrame(() =>
        parent.current?.querySelector<HTMLElement>(`[data-index="${next}"] .trace-link`)?.focus(),
      );
    } else if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
      const seq = events[i]?.seq;
      if (seq === undefined) return;
      ev.preventDefault();
      setOpen((cur) => {
        const nextOpen = new Set(cur);
        if (ev.key === "ArrowRight") nextOpen.add(seq);
        else nextOpen.delete(seq);
        return nextOpen;
      });
    }
  };

  const toggle = (seq: number) =>
    setOpen((cur) => {
      const next = new Set(cur);
      if (next.has(seq)) next.delete(seq);
      else next.add(seq);
      return next;
    });

  if (events.length === 0) {
    return <div className="empty">No events yet. Steps appear here as the run emits them.</div>;
  }
  return (
    <div className="trace" role="table" aria-label="Run trace" aria-rowcount={events.length}>
      <div className="trace-row trace-head" role="row">
        <span role="columnheader" className="trace-seq">seq</span>
        <span role="columnheader">kind</span>
        <span role="columnheader">actor</span>
        <span role="columnheader">recorded</span>
      </div>
      <div ref={parent} className="trace-scroll" style={{ height }} onKeyDown={onKeyDown}>
        <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
          {virtualizer.getVirtualItems().map((item) => {
            const e = events[item.index]!;
            const p = e.payload as P;
            const expanded = open.has(e.seq);
            const steps = e.kind === "finding.emitted" ? (p.producing_step_ids as string[]) : [];
            return (
              <div
                key={e.seq}
                ref={virtualizer.measureElement}
                data-index={item.index}
                className="trace-item"
                style={{ position: "absolute", top: 0, left: 0, right: 0, transform: `translateY(${item.start}px)` }}
              >
                <div
                  role="row"
                  className="trace-row"
                  data-kind={e.kind}
                  aria-selected={e.seq === selectedSeq}
                  data-testid={`trace-${e.seq}`}
                >
                  <span role="cell" className="trace-seq mono">
                    <button
                      type="button"
                      className="trace-toggle"
                      tabIndex={-1}
                      aria-expanded={expanded}
                      aria-label={`${expanded ? "Collapse" : "Expand"} event ${e.seq}`}
                      onClick={() => toggle(e.seq)}
                    >
                      {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </button>
                    <button
                      type="button"
                      className="trace-link"
                      aria-label={`Event ${e.seq}, ${e.kind}. Arrow keys move between events; right expands.`}
                      onClick={() => onSelect?.(e)}
                    >
                      {e.seq}
                    </button>
                  </span>
                  <span role="cell" className="trace-kind mono">{e.kind}</span>
                  <span role="cell" className="trace-actor">{e.actor}</span>
                  <span role="cell" className="trace-desc">
                    {describe(e)}
                    {steps.length > 0 && (
                      <span className="trace-why">
                        {" "}
                        why:{" "}
                        {steps.map((k) => {
                          const seq = keyToSeq.get(k);
                          return seq === undefined ? (
                            <code key={k}>{k}</code>
                          ) : (
                            <button
                              key={k}
                              type="button"
                              className="trace-link"
                              onClick={() => onSelect?.(events.find((x) => x.seq === seq)!)}
                            >
                              step {seq}
                            </button>
                          );
                        })}
                        {findingLink?.(String(p.finding_id), String(p.finding_ref))}
                      </span>
                    )}
                  </span>
                </div>
                {expanded && (
                  <pre className="trace-payload" aria-label={`Payload of event ${e.seq}`}>
                    {JSON.stringify(
                      {
                        node_id: e.node_id,
                        specialist: e.specialist,
                        span_id: e.span_id,
                        ts: e.ts,
                        payload: e.payload,
                        payload_hash: e.payload_hash,
                      },
                      null,
                      2,
                    )}
                  </pre>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
