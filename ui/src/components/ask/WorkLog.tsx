"use client";
/**
 * Amber's working, as a chat response: one block per plan node (a specialist's tool call) with
 * the steps, tool calls, model calls, verifier checks, findings and handoffs it recorded, in seq
 * order. Every row is a recorded event and links to it in the trace. Formatting only.
 */
import {
  ArrowRightLeft,
  ChevronRight,
  Cpu,
  Diamond,
  FileSearch,
  Flag,
  Hand,
  ListChecks,
  ShieldCheck,
  Wrench,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import type { RunEvent } from "@/contract";
import { traceHref } from "@/lib/links";
import type { RunState } from "@/lib/reducer";
import { specialistLabel, specialistPaint, toolShort } from "@/lib/specialists";
import { describe } from "../TraceTimeline";
import { StatusChip } from "../StatusChip";

type P = Record<string, unknown>;

/** Rows shown per node before "show earlier"; the trace holds every event. */
const ROWS = 14;

/** The kinds a work block lists (step.started and tool.started are implied by their finish). */
const SHOWN: Record<string, [LucideIcon, string]> = {
  "step.finished": [ListChecks, "step"],
  "tool.call": [Wrench, "tool"],
  "llm.call": [Cpu, "model"],
  "verifier.result": [ShieldCheck, "verify"],
  "gate.fired": [Diamond, "gate"],
  "finding.emitted": [Flag, "finding"],
  "handoff.requested": [ArrowRightLeft, "handoff"],
  "handoff.scheduled": [ArrowRightLeft, "handoff"],
  "handoff.released": [ArrowRightLeft, "handoff"],
  "handoff.denied": [ArrowRightLeft, "handoff"],
  "open_item.created": [Hand, "needs you"],
  "egress.decision": [FileSearch, "egress"],
};

export function isNodeStep(e: RunEvent): boolean {
  return String((e.payload as P).step_name ?? "").startsWith("node:");
}

/** ms between two ISO stamps (0 when either is missing or unreadable). */
function span(a?: string, b?: string): number {
  if (!a || !b) return 0;
  const d = Date.parse(b) - Date.parse(a);
  return Number.isFinite(d) && d > 0 ? d : 0;
}

export function fmtMs(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
}

function rowText(e: RunEvent): string {
  const p = e.payload as P;
  if (e.kind === "step.finished") return `${String(p.step_name)}${p.phase ? ` · ${String(p.phase)}` : ""}`;
  if (e.kind === "verifier.result") {
    const checks = Object.entries((p.checks ?? {}) as P);
    return checks.length === 0 ? `claim ${String(p.finding_id ?? p.claim_id)} · no check recorded` : describe(e);
  }
  return describe(e) || e.kind;
}

function Checks({ e }: { e: RunEvent }) {
  const checks = Object.entries(((e.payload as P).checks ?? {}) as Record<string, string>);
  if (checks.length === 0) return null;
  return (
    <span className="vchips" aria-label="Verifier checks">
      {checks.map(([k, v]) => (
        <span key={k} className="vchip" data-out={v}>{k}<span className="sr-only"> {v}</span></span>
      ))}
    </span>
  );
}

export interface NodeBlockData {
  nodeId: string;
  specialist: string | null;
  tool: string | null;
  status: string;
  events: RunEvent[];
  counts: { steps: number; tools: number; models: number; findings: number };
  ms: number;
}

/** Group the visible events by plan node, in the order the nodes first appear. */
export function nodeBlocks(events: readonly RunEvent[], state: RunState): NodeBlockData[] {
  const order: string[] = [];
  const by = new Map<string, RunEvent[]>();
  for (const e of events) {
    if (!e.node_id) continue;
    if (!by.has(e.node_id)) {
      by.set(e.node_id, []);
      order.push(e.node_id);
    }
    by.get(e.node_id)!.push(e);
  }
  // planned nodes with nothing recorded yet still show, as planned
  for (const id of Object.keys(state.nodes)) if (!by.has(id)) { by.set(id, []); order.push(id); }
  return order.map((id) => {
    const evs = by.get(id)!;
    const n = state.nodes[id];
    return {
      nodeId: id,
      specialist: n?.specialist ?? null,
      tool: n?.tool ?? null,
      status: n?.status ?? "planned",
      events: evs,
      counts: {
        steps: evs.filter((e) => e.kind === "step.finished" && !isNodeStep(e)).length,
        tools: evs.filter((e) => e.kind === "tool.call").length,
        models: evs.filter((e) => e.kind === "llm.call").length,
        findings: evs.filter((e) => e.kind === "finding.emitted").length,
      },
      ms: span(evs[0]?.ts, evs[evs.length - 1]?.ts),
    };
  });
}

function NodeBlock({ runId, b }: { runId: string; b: NodeBlockData }) {
  // open once anything is recorded; the handler's own toggle wins afterwards
  const [toggled, setToggled] = useState<boolean | null>(null);
  const open = toggled ?? b.status !== "planned";
  const [all, setAll] = useState(false);
  const every = b.events.filter((e) => SHOWN[e.kind] && !(e.kind === "step.finished" && isNodeStep(e)));
  const rows = all ? every : every.slice(-ROWS);
  const t0 = b.events[0]?.ts;
  const parts = [
    `${b.counts.steps} step${b.counts.steps === 1 ? "" : "s"}`,
    `${b.counts.tools} tool call${b.counts.tools === 1 ? "" : "s"}`,
    b.counts.models > 0 ? `${b.counts.models} model call${b.counts.models === 1 ? "" : "s"}` : "no model call",
    b.counts.findings > 0 ? `${b.counts.findings} finding${b.counts.findings === 1 ? "" : "s"}` : null,
  ].filter(Boolean);
  return (
    <li className="wl-node" data-paint={specialistPaint(b.specialist)} data-status={b.status}>
      <button type="button" className="wl-head" aria-expanded={open} onClick={() => setToggled(!open)}>
        <ChevronRight size={14} aria-hidden="true" className="wl-caret" />
        <i className="wl-line" aria-hidden="true" />
        <span className="wl-name">{specialistLabel(b.specialist)}</span>
        {b.tool && <span className="wl-tool mono">{toolShort(b.tool)}</span>}
        <StatusChip status={b.status} />
        <span className="wl-meta">{parts.join(" · ")}{b.ms > 0 ? ` · ${fmtMs(b.ms)}` : ""}</span>
      </button>
      {open && (
        rows.length === 0 ? (
          <p className="wl-empty note">{b.status === "planned" ? "Planned; nothing recorded yet." : "No step recorded yet."}</p>
        ) : (
          <>
          {every.length > rows.length && (
            <button type="button" className="wl-more" onClick={() => setAll(true)}>
              Show {every.length - rows.length} earlier event{every.length - rows.length === 1 ? "" : "s"}
            </button>
          )}
          <ol className="wl-rows">
            {rows.map((e) => {
              const [Icon, word] = SHOWN[e.kind]!;
              return (
                <li key={e.seq} className="wl-row" data-kind={e.kind}>
                  <span className="wl-t mono" title={e.ts}>+{fmtMs(span(t0, e.ts))}</span>
                  <Icon size={13} aria-hidden="true" className="wl-icon" />
                  <span className="wl-kind">{word}</span>
                  <Link href={traceHref(runId, { step: e.seq })} className="wl-text">
                    {rowText(e)}
                  </Link>
                  {e.kind === "verifier.result" && <Checks e={e} />}
                </li>
              );
            })}
          </ol>
          </>
        )
      )}
    </li>
  );
}

export function WorkLog({ runId, events, state }: { runId: string; events: readonly RunEvent[]; state: RunState }) {
  const blocks = nodeBlocks(events, state);
  if (blocks.length === 0) return <p className="note">No plan recorded yet.</p>;
  return (
    <ol className="worklog" aria-label="Specialist work">
      {blocks.map((b) => <NodeBlock key={b.nodeId} runId={runId} b={b} />)}
    </ol>
  );
}
