"use client";
/**
 * Everything Amber does for one turn, folded into one line between the request and the answer.
 * Closed it says what is happening now and for how long; opened it is a tree: Amber's steps are the
 * trunk, what each step did branches off it, and agents sent out together hang from the same branch.
 * A tool call is a one-line leaf; a specialist or sub-agent is a card of its own (AgentCard).
 * Display only.
 */
import { AlertCircle, Check, ChevronRight, Crop, FileSearch, Globe, Loader2 } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { AgentCard } from "@/components/ask/AgentCard";
import { MarkdownMessage } from "@/components/ask/MarkdownMessage";
import type { ChatToolEvent } from "@/lib/api";
import { Gates } from "@/components/ask/Gates";
import { extractTimedGates, type HandoffVerdict } from "@/lib/handoffs";
import { fold } from "@/lib/reducer";
import type { RunStream } from "@/lib/sse";
import { specialistLabel } from "@/lib/specialists";

export interface ActivityRun {
  runId: string;
  specialist?: string;
  parentRunId?: string;
  parentNodeId?: string;
}

/** What the log knows of an agent before its run is read. */
export interface AgentFace {
  name: string;
  specialist: string | null;
  running: boolean;
  failed: boolean;
  time: string;
  /** what it handed back to Amber */
  report: string;
}

interface AgentActivityProps {
  inFlight: boolean;
  /** the answer failed or stopped early: the trace is not shown as completed */
  unfinished?: boolean;
  statusText?: string;
  statusHistory?: string[];
  /** the same statuses with the time each arrived; older turns have none */
  statusLog?: { message: string; at: number }[];
  thoughtText?: string;
  toolCalls?: ChatToolEvent[];
  startedAt?: number;
  endedAt?: number;
  runs?: ActivityRun[];
  /** Live event streams per run id, used for parent-child handoff trees and 5s approval banners. */
  streams?: Record<string, RunStream>;
  /** Operator verdicts keyed by handoff_id. */
  verdicts?: Record<string, HandoffVerdict>;
  /** Handle Approve/Deny on a timed handoff inside the Thinking process. */
  onGateVerdict?: (handoffId: string, verdict: "approve_handoff" | "deny_handoff", runId: string) => Promise<{ state: string; reason: string | null }>;
  /** a specialist's card, from its recorded run; mounted once the log has been opened */
  renderAgent?: (runId: string, face: AgentFace) => ReactNode;
}

export function clock(ms: number): string {
  if (ms < 1000) return "<1s";
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

/** The current time, ticking each second while `active`. */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}

/** The server's status line without its size and step prefixes. */
export function phaseLabel(message: string): string {
  const text = message
    .replace(/^\[[^\]]*\]\s*/, "")
    .replace(/^Step \d+[^:]*:\s*/, "")
    .replace(/^(Running \d+ (?:checks? in parallel|check)) \(.*$/, "$1")
    .replace(/(\.\.\.|…)$/, "");
  if (text.startsWith("Planning checks")) return "Planning";
  if (text.startsWith("Reconciling tool outputs")) return "Thinking it through";
  return text;
}

const GROUPED: Record<string, string> = { crop_evidence_image: "Cropped evidence", inspect_document_page: "Looked at pages" };
const NAMED: Record<string, string> = { ...GROUPED, search_web: "Web search", read_web_urls: "Read web pages", list_documents: "Listed documents" };

/** The specialist a call asks for, or null when it is not a specialist run. */
function specialistOf(tc: ChatToolEvent, runs: ActivityRun[]): string | null {
  const target = tc.tool === "run_specialist" ? String(tc.args?.target ?? "") : tc.tool;
  if (!target || tc.tool.startsWith("agent:") || NAMED[target]) return null;
  if (target.startsWith("suite.")) return "suite";
  const known = specialistLabel(target) !== target.replace(/_/g, " ") || runs.some((r) => r.specialist === target);
  return known || tc.tool === "run_specialist" ? target : null;
}

interface Row {
  key: string;
  name: string;
  calls: ChatToolEvent[];
  /** a spawned sub-agent */
  agent: boolean;
  /** the specialist or sub-agent role; null for a plain tool call */
  specialist: string | null;
  runId: string | null;
  parentRunId?: string;
  parentNodeId?: string;
  parentCallId?: string;
  startedAt?: number;
}

/** One row per call; repeated page looks and crops share one. Each run is claimed by one row. */
function rowsOf(calls: ChatToolEvent[], runs: ActivityRun[]): Row[] {
  const claimed = new Set(calls.flatMap((c) => (c.run_id ? [c.run_id] : [])));
  const rows: Row[] = [];
  for (const [i, tc] of calls.entries()) {
    const spec = specialistOf(tc, runs);
    let runId = tc.run_id ?? null;
    if (spec && !runId) {
      runId = runs.find((r) => r.specialist === spec && !claimed.has(r.runId))?.runId ?? null;
      if (runId) claimed.add(runId);
    }
    const agent = tc.tool.startsWith("agent:");
    const name = agent
      ? tc.tool.slice(6).replace(/_/g, " ")
      : spec
        ? spec === "suite" ? "Full package review" : specialistLabel(spec)
        : (NAMED[tc.tool] ?? tc.tool.replace(/_/g, " "));
    const last = rows[rows.length - 1];
    if (GROUPED[tc.tool] && last?.calls[0]?.tool === tc.tool) last.calls.push(tc);
    else {
      const specialist = agent ? tc.tool.slice(6) : spec;
      const runMeta = runId ? runs.find((r) => r.runId === runId) : undefined;
      const parentCallId = typeof tc.args?.parent_call_id === "string" ? tc.args.parent_call_id : undefined;
      rows.push({
        key: tc.call_id ?? `${tc.tool}-${i}`,
        name,
        calls: [tc],
        agent,
        specialist,
        runId,
        parentRunId: runMeta?.parentRunId,
        parentNodeId: runMeta?.parentNodeId,
        parentCallId,
        startedAt: tc.startedAt,
      });
    }
  }
  // a run no call names (older turns or coordinator follow-up child runs) still has a place to be opened
  for (const r of runs) {
    if (!rows.some((row) => row.runId === r.runId) && !claimed.has(r.runId)) {
      rows.push({
        key: r.runId,
        name: specialistLabel(r.specialist ?? "specialist run"),
        calls: [],
        agent: false,
        specialist: r.specialist ?? null,
        runId: r.runId,
        parentRunId: r.parentRunId,
        parentNodeId: r.parentNodeId,
      });
    }
  }
  return rows;
}

const statusOf = (row: Row) =>
  row.calls.some((c) => c.status === "running") ? "running" : row.calls.some((c) => c.status === "error") ? "error" : "done";

function rowMs(row: Row, now: number): number | null {
  const starts = row.calls.flatMap((c) => (c.startedAt ? [c.startedAt] : []));
  if (starts.length === 0) {
    const reported = row.calls.flatMap((c) => (typeof c.latency_ms === "number" ? [c.latency_ms] : []));
    return reported.length ? reported.reduce((a, b) => a + b, 0) : null;
  }
  const end = statusOf(row) === "running" ? now : Math.max(...row.calls.map((c) => c.endedAt ?? c.startedAt ?? 0));
  return Math.max(0, end - Math.min(...starts));
}

function RowIcon({ row }: { row: Row }) {
  const status = statusOf(row);
  const tool = row.calls[0]?.tool ?? "";
  if (status === "running") return <Loader2 className="size-3.5 shrink-0 animate-spin text-foreground" aria-hidden="true" />;
  if (status === "error") return <AlertCircle className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />;
  const Icon = tool === "crop_evidence_image" ? Crop : tool === "search_web" || tool === "read_web_urls" ? Globe
    : tool === "inspect_document_page" ? FileSearch : Check;
  return <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />;
}

const outputOf = (row: Row) => row.calls.map((c) => c.detail ?? "").filter(Boolean).join("\n\n");

function Output({ name, text }: { name: string; text: string }) {
  return (
    <div
      role="region"
      aria-label={`${name} output`}
      tabIndex={0}
      className="max-h-72 overflow-y-auto pr-2 leading-relaxed break-words text-muted-foreground"
    >
      <MarkdownMessage text={text} />
    </div>
  );
}

/** Intra-run handoff branches rendered from recorded edges & handoff events (never inferred). */
function RunHandoffBranches({ runId, streams }: { runId: string; streams?: Record<string, RunStream> }) {
  const events = streams?.[runId]?.events;
  if (!events || events.length === 0) return null;
  const state = fold(events, { runId });
  const edges = state.edges.filter((e) => e.kind === "handoff" || e.kind === "follow_up");
  const denied = events.filter((e) => e.kind === "handoff.denied");
  if (edges.length === 0 && denied.length === 0) return null;

  const renderEdgeTree = (fromNodeId: string): ReactNode[] => {
    const outgoing = edges.filter((e) => e.from === fromNodeId);
    const localDenied = denied.filter((d) => d.node_id === fromNodeId);
    return [
      ...outgoing.map((edge) => {
        const target = state.nodes[edge.to];
        const handoff = state.handoffs[edge.edge_id];
        const status = handoff?.state === "denied"
          ? "denied"
          : (handoff as { decision_source?: string } | undefined)?.decision_source === "automatic"
            ? `${target?.status ?? "scheduled"} · auto-approved`
            : target?.status ?? handoff?.state ?? "scheduled";
        return (
          <li key={edge.edge_id} className="tree-node text-xs text-muted-foreground" data-node-id={edge.to}>
            <div className="flex items-center gap-2 py-0.5">
              <span className="font-medium text-foreground">{specialistLabel(target?.specialist ?? handoff?.target_specialist ?? "specialist")}</span>
              <span>· {status}</span>
            </div>
            {(edges.some((e) => e.from === edge.to) || denied.some((d) => d.node_id === edge.to)) && (
              <ul className="tree" aria-label="Delegated specialist branches">{renderEdgeTree(edge.to)}</ul>
            )}
          </li>
        );
      }),
      ...localDenied.map((d) => {
        const dp = d.payload as Record<string, unknown>;
        return (
          <li key={`denied-${d.seq}`} className="tree-node text-xs text-muted-foreground" data-status="denied">
            <div className="flex items-center gap-2 py-0.5">
              <span className="font-medium text-foreground">{specialistLabel(String(dp.target_specialist ?? "specialist"))}</span>
              <span>· denied by operator</span>
            </div>
          </li>
        );
      }),
    ];
  };

  const childTargets = new Set(edges.map((e) => e.to));
  const roots = Object.keys(state.nodes).filter((id) => !childTargets.has(id));
  const branches = roots.flatMap((id) => renderEdgeTree(id));
  if (branches.length === 0) return null;
  return <ul className="tree" aria-label="Delegated specialist branches">{branches}</ul>;
}

/** A specialist or sub-agent: its own card, never a tool line. */
function AgentRow({ row, now, seen, renderAgent, streams }: { row: Row; now: number; seen: boolean; renderAgent?: AgentActivityProps["renderAgent"]; streams?: Record<string, RunStream> }) {
  const status = statusOf(row);
  const ms = rowMs(row, now);
  const face: AgentFace = {
    name: row.name,
    specialist: row.specialist,
    running: status === "running",
    failed: status === "error",
    time: ms === null ? "" : clock(ms),
    report: outputOf(row),
  };
  if (seen && row.runId && renderAgent) {
    return (
      <>
        {renderAgent(row.runId, face)}
        <RunHandoffBranches runId={row.runId} streams={streams} />
      </>
    );
  }
  const args = row.calls[0]?.args ?? {};
  const task = row.agent && typeof args.task === "string" ? args.task : "";
  const documents = row.agent && Array.isArray(args.document_ids) ? args.document_ids.length : 0;
  const model = row.calls.find((c) => c.model_id)?.model_id;
  const line = task
    || (face.running ? "working" : face.failed ? "stopped with an error" : "finished");
  return (
    <AgentCard
      name={row.name}
      specialist={row.specialist}
      kind={row.agent ? "Sub-agent" : "Specialist agent"}
      running={face.running}
      status={face.running ? "running" : face.failed ? "error" : "done"}
      time={face.time}
      line={line}
    >
      {(task || documents > 0 || model) && (
        <div className="flex flex-col gap-1">
          {task && <p className="max-w-[70ch] text-[13px] leading-relaxed text-foreground">{task}</p>}
          <p className="flex flex-wrap gap-x-3 text-muted-foreground">
            <span>Own context</span>
            {documents > 0 && <span>{documents} document{documents === 1 ? "" : "s"} handed to it</span>}
            {model && <span>{model}</span>}
          </p>
        </div>
      )}
      {face.report
        ? <Output name={row.name} text={face.report} />
        : <p className="text-muted-foreground">{face.running ? "Nothing handed back yet." : "It handed nothing back."}</p>}
    </AgentCard>
  );
}

function StepRow({ row, now }: { row: Row; now: number }) {
  const status = statusOf(row);
  const ms = rowMs(row, now);
  const details = outputOf(row);
  const model = row.calls.find((c) => c.model_id)?.model_id;
  const expandable = Boolean(details);
  const head = (
    <>
      <RowIcon row={row} />
      <span className="min-w-0 truncate first-letter:uppercase">{row.name}</span>
      {row.calls.length > 1 && <span className="text-muted-foreground">×{row.calls.length}</span>}
      <span className="sr-only">{status}</span>
      {status === "error" && <span className="text-[10px] text-destructive" aria-hidden="true">failed</span>}
      <span className="ml-auto shrink-0 pl-2 font-mono text-[11px] tabular-nums text-muted-foreground">{ms === null ? "" : clock(ms)}</span>
      <ChevronRight className={`size-3 shrink-0 text-muted-foreground transition-transform group-open/row:rotate-90 ${expandable ? "" : "invisible"}`} aria-hidden="true" />
    </>
  );
  if (!expandable) return <div className="flex items-center gap-2 py-1">{head}</div>;
  return (
    <details className="group/row">
      <summary className="flex cursor-pointer list-none items-center gap-2 py-1 hover:text-foreground">{head}</summary>
      <div className="mb-2 flex flex-col gap-2 rounded-lg border bg-card/50 p-3">
        {model && <p className="font-mono text-[10px] text-muted-foreground">{model}</p>}
        <Output name={row.name} text={details} />
      </div>
    </details>
  );
}

export function AgentActivity(p: AgentActivityProps) {
  const { inFlight, unfinished, statusText, statusHistory = [], thoughtText, toolCalls = [], runs = [], streams = {}, verdicts = {}, onGateVerdict } = p;
  const now = useNow(inFlight);
  // agent cards read their runs only once someone has opened the log; auto-open while a timed handoff counts down
  const [seen, setSeen] = useState(false);
  const [userOpen, setUserOpen] = useState<boolean | undefined>(undefined);
  const rows = rowsOf(toolCalls, runs);
  const runEvents = runs.flatMap((r) => streams[r.runId]?.events ?? []);
  const { timed, runByHandoff } = extractTimedGates(runEvents, verdicts);
  const hasPendingTimed = timed.some((g) => g.verdict === null);
  const effectiveOpen = userOpen ?? (hasPendingTimed ? true : undefined);

  if (!inFlight && !statusText && statusHistory.length === 0 && !thoughtText && rows.length === 0 && timed.length === 0) return null;

  const rowRunIds = new Set(rows.flatMap((r) => (r.runId ? [r.runId] : [])));
  const rowCallIds = new Set(rows.flatMap((r) => r.calls.flatMap((c) => (c.call_id ? [c.call_id] : []))));
  const parentRowOf = (row: Row): Row | undefined => {
    if (row.parentCallId && rowCallIds.has(row.parentCallId)) {
      return rows.find((r) => r.calls.some((c) => c.call_id === row.parentCallId));
    }
    if (row.parentRunId && rowRunIds.has(row.parentRunId)) {
      return rows.find((r) => r.runId === row.parentRunId);
    }
    return undefined;
  };
  const topRows = rows.filter((r) => parentRowOf(r) === undefined);

  const log: { message: string; at?: number }[] = p.statusLog?.length ? p.statusLog : statusHistory.map((message) => ({ message }));
  const end = inFlight ? now : p.endedAt;
  // each step belongs to the status that was current when it started
  const phases = log.map((s, i) => ({ ...s, until: log[i + 1]?.at ?? end, rows: [] as Row[] }));
  const loose: Row[] = [];
  for (const row of topRows) {
    const home = row.startedAt ? phases.findLast((ph) => ph.at !== undefined && ph.at <= row.startedAt!) : undefined;
    (home ? home.rows : loose).push(row);
  }

  const total = p.startedAt && end ? clock(end - p.startedAt) : null;
  const agents = rows.filter((r) => r.agent).length;
  const specialists = new Set(rows.flatMap((r) => (r.runId ? [r.runId] : []))).size;
  const count = (n: number, word: string) => (n > 0 ? [`${n} ${word}${n === 1 ? "" : "s"}`] : []);
  const running = rows.filter((r) => statusOf(r) === "running").map((r) => r.name);
  const doing = running.length ? running.slice(0, 2).join(", ") + (running.length > 2 ? ` +${running.length - 2}` : "")
    : statusText ? phaseLabel(statusText) : "Working";
  const title = inFlight
    ? doing
    : [
        unfinished ? "Stopped before finishing" : total ? `Worked for ${total}` : "How Amber got there",
        ...count(specialists, "specialist"),
        ...count(agents, "sub-agent"),
        ...(unfinished && total ? [total] : []),
      ].join(" · ");

  const leaf = (row: Row): ReactNode => {
    const agent = Boolean(row.specialist || row.runId);
    const childRows = rows.filter((r) => parentRowOf(r) === row);
    return (
      <li key={row.key} className="tree-node" data-agent={agent || undefined} data-live={statusOf(row) === "running" || undefined}>
        {agent
          ? <AgentRow row={row} now={now} seen={seen} renderAgent={p.renderAgent} streams={streams} />
          : <StepRow row={row} now={now} />}
        {childRows.length > 0 && <ul className="tree" aria-label="Nested agent calls">{childRows.map(leaf)}</ul>}
      </li>
    );
  };

  return (
    <div className="activity-wrap flex flex-col gap-2">
      <details
        className="activity group/work text-xs"
        open={effectiveOpen}
        onToggle={(e) => {
          const isOpen = e.currentTarget.open;
          setUserOpen(isOpen);
          if (isOpen) setSeen(true);
        }}
      >
        <summary className="flex cursor-pointer list-none items-center gap-2 py-1 text-muted-foreground hover:text-foreground">
          {inFlight ? (
            <Loader2 className="size-3.5 shrink-0 animate-spin text-foreground" aria-hidden="true" />
          ) : unfinished ? (
            <AlertCircle className="size-3.5 shrink-0" aria-hidden="true" />
          ) : (
            <Check className="size-3.5 shrink-0" aria-hidden="true" />
          )}
          {inFlight ? (
            <Shimmer as="span" className="truncate font-medium text-xs first-letter:uppercase">{title}</Shimmer>
          ) : (
            <span className="truncate font-medium">{title}</span>
          )}
          {inFlight && total && <span className="shrink-0 font-mono text-[11px] tabular-nums">{total}</span>}
          <ChevronRight className="size-3.5 shrink-0 transition-transform group-open/work:rotate-90" aria-hidden="true" />
        </summary>
        {timed.length > 0 && onGateVerdict && (
          <div className="my-2" aria-label="Pending handoffs">
            <Gates
              gates={timed}
              onVerdict={(hid, cmd) => onGateVerdict(hid, cmd, runByHandoff.get(hid) ?? "")}
            />
          </div>
        )}
        <ul className="tree" aria-label="Amber tool activity">
          {phases.map((ph, i) => {
            const live = inFlight && i === phases.length - 1;
            return (
              <li key={i} className="tree-node" data-live={live || undefined}>
                <div className="flex items-center gap-2 py-1 text-muted-foreground">
                  <span className="tree-dot" data-live={live || undefined} aria-hidden="true" />
                  <span className="min-w-0 truncate">{phaseLabel(ph.message)}</span>
                  {ph.at !== undefined && ph.until !== undefined && (
                    <span className="ml-auto shrink-0 pr-5 font-mono text-[11px] tabular-nums">{clock(ph.until - ph.at)}</span>
                  )}
                </div>
                {ph.rows.length > 0 && <ul className="tree">{ph.rows.map(leaf)}</ul>}
              </li>
            );
          })}
          {loose.map(leaf)}
          {thoughtText && (
            <li className="tree-node">
              <details>
                <summary className="cursor-pointer list-none py-1 text-muted-foreground hover:text-foreground">Reasoning</summary>
                <p className="max-h-72 overflow-y-auto whitespace-pre-wrap pr-2 leading-relaxed text-muted-foreground">{thoughtText}</p>
              </details>
            </li>
          )}
        </ul>
      </details>
      {hasPendingTimed && effectiveOpen === false && onGateVerdict && (
        <div aria-label="Pending handoffs">
          <Gates
            gates={timed.filter((g) => g.verdict === null)}
            onVerdict={(hid, cmd) => onGateVerdict(hid, cmd, runByHandoff.get(hid) ?? "")}
          />
        </div>
      )}
    </div>
  );
}
