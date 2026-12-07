"use client";
/**
 * Everything Amber does for one turn, folded into one line between the request and the answer.
 * Closed it says what is happening now and for how long; opened it lists the steps; a step opens
 * to what it found, and a specialist step opens further to its recorded run. Display only.
 */
import { AlertCircle, Bot, Check, ChevronRight, Cpu, Crop, FileSearch, Globe, Loader2 } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { MarkdownMessage } from "@/components/ask/MarkdownMessage";
import type { ChatToolEvent } from "@/lib/api";
import { specialistLabel } from "@/lib/specialists";

export interface ActivityRun {
  runId: string;
  specialist?: string;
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
  /** the inside of a specialist's recorded run; mounted when its step is opened */
  renderRun?: (runId: string) => ReactNode;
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
  agent: boolean;
  runId: string | null;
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
    else rows.push({ key: tc.call_id ?? `${tc.tool}-${i}`, name, calls: [tc], agent, runId, startedAt: tc.startedAt });
  }
  // a run no call names (older turns) still has a place to be opened
  for (const r of runs) {
    if (!rows.some((row) => row.runId === r.runId) && !claimed.has(r.runId)) {
      rows.push({ key: r.runId, name: specialistLabel(r.specialist ?? "specialist run"), calls: [], agent: false, runId: r.runId });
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
  if (status === "running") return <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" aria-hidden="true" />;
  if (status === "error") return <AlertCircle className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />;
  const Icon = row.agent ? Bot : tool === "crop_evidence_image" ? Crop : tool === "search_web" || tool === "read_web_urls" ? Globe
    : tool === "inspect_document_page" ? FileSearch : row.runId ? Cpu : Check;
  return <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />;
}

function StepRow({ row, now, renderRun }: { row: Row; now: number; renderRun?: (runId: string) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const status = statusOf(row);
  const ms = rowMs(row, now);
  const details = row.calls.map((c) => c.detail ?? "").filter(Boolean).join("\n\n");
  const model = row.calls.find((c) => c.model_id)?.model_id;
  const expandable = Boolean(details || (row.runId && renderRun));
  const head = (
    <>
      <RowIcon row={row} />
      <span className="min-w-0 truncate first-letter:uppercase">{row.name}</span>
      {row.calls.length > 1 && <span className="text-muted-foreground">×{row.calls.length}</span>}
      {row.agent && <span className="text-[10px] text-muted-foreground">sub-agent</span>}
      <span className="sr-only">{status}</span>
      {status === "error" && <span className="text-[10px] text-destructive" aria-hidden="true">failed</span>}
      <span className="ml-auto shrink-0 pl-2 font-mono text-[11px] tabular-nums text-muted-foreground">{ms === null ? "" : clock(ms)}</span>
      <ChevronRight className={`size-3 shrink-0 text-muted-foreground transition-transform group-open/row:rotate-90 ${expandable ? "" : "invisible"}`} aria-hidden="true" />
    </>
  );
  if (!expandable) return <div className="flex items-center gap-2 py-1">{head}</div>;
  return (
    <details className="group/row" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="flex cursor-pointer list-none items-center gap-2 py-1 hover:text-foreground">{head}</summary>
      <div className="mb-2 ml-1.5 flex flex-col gap-2 border-l border-border/70 pl-3">
        {model && <p className="font-mono text-[10px] text-muted-foreground">{model}</p>}
        {details && (
          <div
            role="region"
            aria-label={`${row.name} output`}
            tabIndex={0}
            className="max-h-72 overflow-y-auto pr-2 leading-relaxed break-words text-muted-foreground"
          >
            <MarkdownMessage text={details} />
          </div>
        )}
        {open && row.runId && renderRun?.(row.runId)}
      </div>
    </details>
  );
}

export function AgentActivity(p: AgentActivityProps) {
  const { inFlight, unfinished, statusText, statusHistory = [], thoughtText, toolCalls = [], runs = [] } = p;
  const now = useNow(inFlight);
  const rows = rowsOf(toolCalls, runs);
  if (!inFlight && !statusText && statusHistory.length === 0 && !thoughtText && rows.length === 0) return null;

  const log: { message: string; at?: number }[] = p.statusLog?.length ? p.statusLog : statusHistory.map((message) => ({ message }));
  const end = inFlight ? now : p.endedAt;
  // each step belongs to the status that was current when it started
  const phases = log.map((s, i) => ({ ...s, until: log[i + 1]?.at ?? end, rows: [] as Row[] }));
  const loose: Row[] = [];
  for (const row of rows) {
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

  return (
    <details className="group/work text-xs">
      <summary className="flex cursor-pointer list-none items-center gap-2 py-1 text-muted-foreground hover:text-foreground">
        {inFlight ? (
          <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" aria-hidden="true" />
        ) : unfinished ? (
          <AlertCircle className="size-3.5 shrink-0 text-warn" aria-hidden="true" />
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
      <div className="mt-1 ml-1.5 flex flex-col gap-1 border-l border-border/70 pl-3" aria-label="Amber tool activity">
        {phases.map((ph, i) => (
          <div key={i}>
            <div className="flex items-center gap-2 py-0.5 text-muted-foreground">
              <span className="size-1.5 shrink-0 rounded-full bg-primary/60" aria-hidden="true" />
              <span className="min-w-0 truncate">{phaseLabel(ph.message)}</span>
              {ph.at !== undefined && ph.until !== undefined && (
                <span className="ml-auto shrink-0 pr-5 font-mono text-[11px] tabular-nums">{clock(ph.until - ph.at)}</span>
              )}
            </div>
            {ph.rows.length > 0 && (
              <div className="pl-3.5">
                {ph.rows.map((row) => <StepRow key={row.key} row={row} now={now} renderRun={p.renderRun} />)}
              </div>
            )}
          </div>
        ))}
        {loose.map((row) => <StepRow key={row.key} row={row} now={now} renderRun={p.renderRun} />)}
        {thoughtText && (
          <details>
            <summary className="cursor-pointer list-none py-1 text-muted-foreground hover:text-foreground">Reasoning</summary>
            <p className="max-h-72 overflow-y-auto whitespace-pre-wrap pr-2 leading-relaxed text-muted-foreground">{thoughtText}</p>
          </details>
        )}
      </div>
    </details>
  );
}
