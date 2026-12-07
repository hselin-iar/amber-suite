"use client";
/**
 * Amber's plan as the specialists work it (AI Elements Plan + Task): one task per plan node (a
 * specialist's tool call) that ticks off as the coordinator records it, and inside each task the
 * steps, tool calls, model calls, verifier checks, findings and handoffs it recorded, in order.
 * Every row is a recorded event and links to it in the trace. Formatting only.
 */
import { checkStatuses } from "@/lib/checks";
import {
  ArrowRightLeft,
  ChevronDown,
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
import { Plan, PlanContent, PlanDescription, PlanHeader, PlanTitle, PlanTrigger } from "@/components/ai-elements/plan";
import { Task, TaskContent, TaskItem, TaskTrigger } from "@/components/ai-elements/task";
import type { RunEvent } from "@/contract";
import { traceHref } from "@/lib/links";
import type { RunState } from "@/lib/reducer";
import { specialistLabel, specialistPaint, toolShort } from "@/lib/specialists";
import { describe } from "../TraceTimeline";
import { StatusIcon, statusTone } from "../StatusChip";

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
  const checks = Object.entries(checkStatuses((e.payload as P).checks));
  if (checks.length === 0) return null;
  return (
    <span className="ml-1 inline-flex flex-wrap gap-1 align-middle" aria-label="Verifier checks">
      {checks.map(([k, v]) => (
        <span key={k} data-out={v} className="vchip inline-flex h-5 items-center rounded-full px-1.5 font-mono text-[11px]"
          style={{ background: `var(--${v === "pass" ? "ok" : v === "fail" ? "bad" : "quiet"}-soft)`, color: `var(--${v === "pass" ? "ok" : v === "fail" ? "bad" : "quiet"})` }}>
          {k}<span className="sr-only"> {v}</span>
        </span>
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

const DONE = new Set(["complete", "partial", "abstained", "needs_human", "blocked", "error"]);

function NodeTask({ runId, b }: { runId: string; b: NodeBlockData }) {
  // open while it runs; the handler's own toggle wins afterwards
  const [toggled, setToggled] = useState<boolean | null>(null);
  const open = toggled ?? b.status === "running";
  const [all, setAll] = useState(false);
  const every = b.events.filter((e) => SHOWN[e.kind] && !(e.kind === "step.finished" && isNodeStep(e)));
  const rows = all ? every : every.slice(-ROWS);
  const t0 = b.events[0]?.ts;
  const parts = [
    b.counts.steps > 0 ? `${b.counts.steps} step${b.counts.steps === 1 ? "" : "s"}` : null,
    b.counts.tools > 0 ? `${b.counts.tools} tool call${b.counts.tools === 1 ? "" : "s"}` : null,
    b.counts.models > 0 ? `${b.counts.models} model call${b.counts.models === 1 ? "" : "s"}` : null,
    b.counts.findings > 0 ? `${b.counts.findings} finding${b.counts.findings === 1 ? "" : "s"}` : null,
    b.ms > 0 ? fmtMs(b.ms) : null,
  ].filter(Boolean);
  const tone = statusTone(b.status);
  return (
    <li className="wl-node" data-paint={specialistPaint(b.specialist)} data-status={b.status}>
      <Task open={open} onOpenChange={setToggled}>
        <TaskTrigger title={specialistLabel(b.specialist)}>
          <button type="button" aria-expanded={open} className="group flex w-full items-center gap-2.5 rounded-md py-1 text-left text-sm hover:text-foreground">
            <StatusIcon
              status={b.status}
              aria-hidden="true"
              className={`size-4 shrink-0 ${b.status === "running" ? "animate-spin" : ""}`}
              style={{ color: `var(--${tone === "stale" ? "warn" : tone})` }}
            />
            <span className="font-medium">{specialistLabel(b.specialist)}</span>
            <span aria-hidden="true" className="size-1.5 rounded-full" style={{ background: `var(--paint-${specialistPaint(b.specialist)})` }} />
            {b.tool && <span className="hidden truncate text-xs text-muted-foreground sm:inline">{toolShort(b.tool).replace(/_/g, " ")}</span>}
            <span className="sr-only">{b.status}</span>
            <span className="ml-auto truncate text-xs text-muted-foreground">{parts.join(" · ")}</span>
            <ChevronDown className="size-4 shrink-0 text-muted-foreground transition-transform group-data-[state=open]:rotate-180" aria-hidden="true" />
          </button>
        </TaskTrigger>
        <TaskContent>
          {rows.length === 0 ? (
            <TaskItem>{b.status === "planned" ? "Waiting to start." : "Nothing recorded yet."}</TaskItem>
          ) : (
            <>
              {every.length > rows.length && (
                <button type="button" className="wl-more text-xs text-muted-foreground underline-offset-2 hover:underline" onClick={() => setAll(true)}>
                  Show {every.length - rows.length} earlier event{every.length - rows.length === 1 ? "" : "s"}
                </button>
              )}
              <ol className="wl-rows flex flex-col gap-1.5">
                {rows.map((e) => {
                  const [Icon, word] = SHOWN[e.kind]!;
                  return (
                    <li key={e.seq} className="wl-row" data-kind={e.kind}>
                      <TaskItem className="grid grid-cols-[3.5rem_1rem_minmax(0,1fr)] items-baseline gap-2">
                        <span className="font-mono text-[11px] tabular-nums" title={e.ts}>+{fmtMs(span(t0, e.ts))}</span>
                        <Icon className="size-3.5 self-center" aria-hidden="true" />
                        <span className="min-w-0">
                          <span className="sr-only">{word}: </span>
                          <Link href={traceHref(runId, { step: e.seq })} className="text-foreground/90 hover:underline">{rowText(e)}</Link>
                          {e.kind === "verifier.result" && <Checks e={e} />}
                        </span>
                      </TaskItem>
                    </li>
                  );
                })}
              </ol>
            </>
          )}
        </TaskContent>
      </Task>
    </li>
  );
}

export function WorkLog({ runId, events, state, live }: { runId: string; events: readonly RunEvent[]; state: RunState; live?: boolean }) {
  const blocks = nodeBlocks(events, state);
  if (blocks.length === 0) return <p className="text-sm text-muted-foreground">No plan recorded yet.</p>;
  const done = blocks.filter((b) => DONE.has(b.status)).length;
  const title = live ? "Working through the plan" : "Plan";
  const description = `${done} of ${blocks.length} specialist task${blocks.length === 1 ? "" : "s"} finished`;
  return (
    <Plan defaultOpen isStreaming={Boolean(live)} className="gap-3 py-4">
      <PlanHeader className="px-4">
        <div>
          <PlanTitle className="text-sm">{title}</PlanTitle>
          <PlanDescription className="text-xs">{description}</PlanDescription>
        </div>
        <PlanTrigger aria-label="Show or hide the plan" />
      </PlanHeader>
      <PlanContent className="px-4">
        <ol className="worklog flex flex-col gap-1" aria-label="Specialist work">
          {blocks.map((b) => <NodeTask key={b.nodeId} runId={runId} b={b} />)}
        </ol>
      </PlanContent>
    </Plan>
  );
}
