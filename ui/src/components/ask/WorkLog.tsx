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
import { useLayoutEffect, useRef, useState } from "react";
import { Plan, PlanContent, PlanDescription, PlanHeader, PlanTitle, PlanTrigger } from "@/components/ai-elements/plan";
import { Task, TaskContent, TaskItem, TaskTrigger } from "@/components/ai-elements/task";
import type { RunEvent } from "@/contract";
import { traceHref } from "@/lib/links";
import type { RunState } from "@/lib/reducer";
import { specialistLabel, specialistPaint, toolShort } from "@/lib/specialists";
import { describe } from "../TraceTimeline";
import { StatusIcon, statusTone } from "../StatusChip";

type P = Record<string, unknown>;

/** Rows rendered at first, and added each time the handler scrolls to the top of the log. */
const ROWS = 40;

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
  if (e.kind.startsWith("handoff.")) {
    const base = describe(e) || e.kind;
    const src = p.decision_source;
    if (e.kind === "handoff.scheduled" && src === "automatic") return `${base} · auto-approved`;
    if (e.kind === "handoff.scheduled" && src === "operator") return `${base} · approved`;
    if (e.kind === "handoff.denied") return `${base} · denied`;
    return base;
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

function NodeTask({ runId, b, startOpen, plain, children }: { runId: string; b: NodeBlockData; startOpen?: boolean; plain?: boolean; children?: React.ReactNode }) {
  // open while it runs; the handler's own toggle wins afterwards
  const [toggled, setToggled] = useState<boolean | null>(null);
  const open = toggled ?? (startOpen || b.status === "running");
  const every = b.events.filter((e) => SHOWN[e.kind] && !(e.kind === "step.finished" && isNodeStep(e)));
  // index of the first rendered row; null follows the newest ROWS
  const [from, setFrom] = useState<number | null>(null);
  const start = from ?? Math.max(0, every.length - ROWS);
  const rows = every.slice(start);
  const log = useRef<HTMLDivElement | null>(null);
  const atEnd = useRef(true);
  const heightBefore = useRef<number | null>(null);
  useLayoutEffect(() => {
    const el = log.current;
    if (!el) return;
    if (heightBefore.current !== null) {
      // older rows were added above: keep what was on screen where it was
      el.scrollTop += el.scrollHeight - heightBefore.current;
      heightBefore.current = null;
    } else if (atEnd.current) el.scrollTop = el.scrollHeight;
  }, [open, start, every.length]);
  const onScroll = (ev: React.UIEvent<HTMLDivElement>) => {
    const el = ev.currentTarget;
    atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
    if (el.scrollTop < 24 && start > 0) {
      heightBefore.current = el.scrollHeight;
      setFrom(Math.max(0, start - ROWS));
    }
  };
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
            {!plain && <span aria-hidden="true" className="size-1.5 rounded-full" style={{ background: `var(--paint-${specialistPaint(b.specialist)})` }} />}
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
            <div ref={log} onScroll={onScroll} role="region" aria-label={`Event log of ${specialistLabel(b.specialist)}, ${every.length} events`} tabIndex={0} className="max-h-80 overflow-y-auto">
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
            </div>
          )}
        </TaskContent>
      </Task>
      {children}
    </li>
  );
}

export interface ChildRunWork {
  runId: string;
  parentNodeId?: string | null;
  events: readonly RunEvent[];
  state: RunState;
}

/** `bare` is the list of tasks alone, for use inside another fold; `startOpen` unfolds a lone task. */
export function WorkLog({ runId, events, state, live, bare, startOpen, childRuns = [] }: {
  runId: string; events: readonly RunEvent[]; state: RunState; live?: boolean; bare?: boolean; startOpen?: boolean; childRuns?: readonly ChildRunWork[];
}) {
  const blocks = nodeBlocks(events, state);
  if (blocks.length === 0) return <p className="text-sm text-muted-foreground">No plan recorded yet.</p>;
  const done = blocks.filter((b) => DONE.has(b.status)).length;
  const ids = new Set(blocks.map((block) => block.nodeId));
  const parents = new Map<string, string>();
  for (const edge of state.edges) {
    if ((edge.kind === "handoff" || edge.kind === "follow_up") && ids.has(edge.from) && !parents.has(edge.to)) {
      parents.set(edge.to, edge.from);
    }
  }
  const deniedByParent = new Map<string, RunEvent[]>();
  for (const e of events) {
    if (e.kind === "handoff.denied" && e.node_id && ids.has(e.node_id)) {
      const list = deniedByParent.get(e.node_id) ?? [];
      list.push(e);
      deniedByParent.set(e.node_id, list);
    }
  }
  const branch = (b: NodeBlockData): React.ReactNode => {
    const children = blocks.filter((child) => parents.get(child.nodeId) === b.nodeId);
    const denied = deniedByParent.get(b.nodeId) ?? [];
    const nestedRuns = childRuns.filter((cr) => cr.parentNodeId === b.nodeId);
    const hasChildren = children.length > 0 || denied.length > 0 || nestedRuns.length > 0;
    return (
      <NodeTask key={b.nodeId} runId={runId} b={b} startOpen={startOpen && blocks.length === 1} plain={bare}>
        {hasChildren && (
          <ol className="ml-4 border-l pl-2" aria-label="Delegated specialist work">
            {children.map(branch)}
            {denied.map((d) => {
              const p = d.payload as P;
              return (
                <li key={`denied-${d.seq}`} className="wl-node wl-denied py-1 text-xs text-muted-foreground" data-status="denied">
                  <span className="font-medium text-foreground/80">{specialistLabel(String(p.target_specialist ?? "specialist"))}</span>
                  {p.tool ? <span className="ml-1.5">{toolShort(String(p.tool)).replace(/_/g, " ")}</span> : null}
                  <span className="ml-2">· Denied</span>
                </li>
              );
            })}
            {nestedRuns.map((cr) => (
              <li key={cr.runId} className="wl-node wl-child-run py-1">
                <WorkLog bare runId={cr.runId} events={cr.events} state={cr.state} childRuns={childRuns} />
              </li>
            ))}
          </ol>
        )}
      </NodeTask>
    );
  };
  const list = (
    <ol className="worklog flex flex-col gap-1" aria-label="Specialist work">
      {blocks.filter((b) => !parents.has(b.nodeId)).map(branch)}
    </ol>
  );
  if (bare) return list;
  const title = live ? "Working through the plan" : "Plan";
  const description = `${done} of ${blocks.length} specialist task${blocks.length === 1 ? "" : "s"} finished`;
  return (
    <Plan defaultOpen isStreaming={Boolean(live)} className="gap-3 border-0 bg-transparent py-0">
      <PlanHeader className="px-0">
        <div>
          <PlanTitle className="text-sm">{title}</PlanTitle>
          <PlanDescription className="text-xs">{description}</PlanDescription>
        </div>
        <PlanTrigger aria-label="Show or hide the plan" />
      </PlanHeader>
      <PlanContent className="px-0">{list}</PlanContent>
    </Plan>
  );
}
