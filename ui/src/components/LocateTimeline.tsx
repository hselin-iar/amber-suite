"use client";
/**
 * The run as locate lines on one time scale. Each lane is a plan node: its steps are painted
 * segments exactly as long as their recorded duration, tool calls are pin flags, model calls are
 * swaths whose depth follows their tokens, verifier results are a row of check marks, and findings
 * and gates are pins. Planned work is chalk. While the run is live a "now" line advances and the
 * running step's paint follows it. Every mark links to its recorded event in the trace.
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { formatMs, tickStep, type Lane, type LocatePlan } from "@/lib/plan-lines";
import { traceHref } from "@/lib/links";
import { StatusChip } from "./StatusChip";

export interface LocateTimelineProps {
  runId: string;
  plan: LocatePlan;
  /** true while events are still arriving for this run (not finished, not replaying) */
  live: boolean;
  selected?: string | null;
}

/** Synthetic or replayed streams carry old timestamps: only follow the wall clock when it is near. */
const FOLLOW_WINDOW_MS = 120_000;

function useNow(plan: LocatePlan, live: boolean): number {
  const [wall, setWall] = useState(() => Date.now());
  useEffect(() => {
    if (!live) return;
    const id = window.setInterval(() => setWall(Date.now()), 250);
    return () => window.clearInterval(id);
  }, [live]);
  if (!live || plan.origin === 0) return plan.end;
  const rel = wall - plan.origin;
  return rel >= plan.end && rel - plan.end < FOLLOW_WINDOW_MS ? rel : plan.end;
}

const CHECK_TONE: Record<string, string> = { pass: "ok", fail: "bad", skip: "quiet" };

function LaneTrack({ lane, runId, now, pct }: { lane: Lane; runId: string; now: number; pct: (t: number) => number }) {
  const maxTokens = Math.max(1, ...lane.models.map((m) => m.tokensIn + m.tokensOut));
  if (lane.start === null && lane.steps.length === 0) {
    return (
      <div className="lt-track" data-paint={lane.paint}>
        <div className="lt-chalk" />
        <span className="lt-planned">{lane.ghost ? "handoff requested, not in the plan" : "planned, nothing recorded yet"}</span>
      </div>
    );
  }
  const nodeEnd = lane.end ?? now;
  const start = lane.start ?? 0;
  return (
    <div className="lt-track" data-paint={lane.paint}>
      {/* chalk only where work is still to come: after "now" on a node that has not finished */}
      {lane.end === null && <div className="lt-chalk" style={{ left: `${pct(now)}%` }} />}
      <div className="lt-span" style={{ left: `${pct(start)}%`, width: `max(10px, ${pct(nodeEnd) - pct(start)}%)` }} />
      {lane.end !== null && (
        <span className="lt-dur" style={{ left: `${pct(nodeEnd)}%` }}>{formatMs(nodeEnd - start)}</span>
      )}
      {lane.steps.map((s) => {
        const end = s.end ?? now;
        return (
          <Link
            key={s.seq}
            href={traceHref(runId, { step: s.seq })}
            className="lt-step"
            data-running={s.end === null || undefined}
            style={{ left: `${pct(s.start)}%`, width: `max(4px, ${pct(end) - pct(s.start)}%)` }}
            aria-label={`Step ${s.name}, ${s.end === null ? "running" : `${s.status}, ${formatMs(end - s.start)}`}`}
            title={`${s.name} · ${s.end === null ? "running" : `${s.status} · ${formatMs(end - s.start)}`}`}
          />
        );
      })}
      {lane.models.map((m) => {
        const depth = 6 + 16 * Math.sqrt((m.tokensIn + m.tokensOut) / maxTokens);
        return (
          <Link
            key={m.seq}
            href={traceHref(runId, { step: m.seq })}
            className="lt-swath"
            style={{ left: `${pct(m.t)}%`, width: `max(3px, ${pct(m.t + m.dur) - pct(m.t)}%)`, height: `${depth}px` }}
            aria-label={`Model call ${m.label}, ${m.tokensIn} tokens in, ${m.tokensOut} out, ${formatMs(m.dur)}`}
            title={`${m.label} · ${m.tokensIn.toLocaleString()} in / ${m.tokensOut.toLocaleString()} out · ${formatMs(m.dur)}`}
          />
        );
      })}
      {lane.tools.map((m) => (
        <Link
          key={m.seq}
          href={traceHref(runId, { step: m.seq })}
          className="lt-flag"
          style={{ left: `${pct(m.t)}%` }}
          aria-label={`Tool call ${m.label}, ${formatMs(m.dur)}`}
          title={`${m.label} · ${formatMs(m.dur)}`}
        />
      ))}
      {lane.checks.map((c) => (
        <Link
          key={c.seq}
          href={traceHref(runId, { step: c.seq })}
          className="lt-checks"
          style={{ left: `${pct(c.t)}%` }}
          aria-label={`Verifier on ${c.claim}: ${c.checks.map(([k, v]) => `${k} ${v}`).join(", ")}`}
          title={`${c.claim} · ${c.checks.map(([k, v]) => `${k} ${v}`).join(" · ")}`}
        >
          {c.checks.map(([k, v]) => (
            <i key={k} data-tone={CHECK_TONE[v] ?? "quiet"} />
          ))}
        </Link>
      ))}
      {lane.findings.map((f) => (
        <Link key={f.seq} href={traceHref(runId, { step: f.seq })} className="lt-pin" style={{ left: `${pct(f.t)}%` }}
          aria-label={`Finding ${f.label} emitted`} title={`finding ${f.label}`} />
      ))}
      {lane.gates.map((g) => (
        <Link key={g.seq} href={traceHref(runId, { step: g.seq })} className="lt-gate" style={{ left: `${pct(g.t)}%` }}
          aria-label={`Gate ${g.label}`} title={`gate ${g.label}`} />
      ))}
    </div>
  );
}

export function LocateTimeline({ runId, plan, live, selected }: LocateTimelineProps) {
  const now = useNow(plan, live);
  if (plan.lanes.length === 0) return null;
  const span = Math.max(plan.end, now, 1) * 1.04;
  const pct = (t: number) => (Math.min(Math.max(t, 0), span) / span) * 100;
  const step = tickStep(span);
  const ticks: number[] = [];
  for (let t = 0; t <= span; t += step) ticks.push(t);

  return (
    <div className="lt" role="figure" aria-label="Locate timeline">
      <div className="lt-row lt-axis">
        <span className="lt-axis-label">elapsed</span>
        <div className="lt-ticks">
          {ticks.map((t) => (
            <span key={t} style={{ left: `${pct(t)}%` }}>{formatMs(t)}</span>
          ))}
        </div>
      </div>
      <div className="lt-body">
        {plan.lanes.map((lane) => (
          <div key={lane.nodeId} className="lt-row" data-paint={lane.paint} data-selected={selected === lane.nodeId || undefined}>
            <div className="lt-label">
              <span className="lt-swatch" aria-hidden="true" />
              <span className="lt-name">{lane.specialist}</span>
              <span className="lt-tool mono">{lane.tool}</span>
              <StatusChip status={lane.status} />
            </div>
            <LaneTrack lane={lane} runId={runId} now={now} pct={pct} />
          </div>
        ))}
        <div className="lt-now" data-live={live || undefined} style={{ ["--now" as string]: String(pct(now) / 100) }}>
          <span>{live ? "now" : "end"} {formatMs(now)}</span>
        </div>
      </div>
      <ul className="lt-legend" aria-label="Legend">
        <li><i className="k-step" />step, as long as it ran</li>
        <li><i className="k-flag" />tool call</li>
        <li><i className="k-swath" />model call, depth by tokens</li>
        <li><i className="k-checks" />verifier checks V1 to V5</li>
        <li><i className="k-pin" />finding emitted</li>
        <li><i className="k-chalk" />planned</li>
      </ul>
    </div>
  );
}
