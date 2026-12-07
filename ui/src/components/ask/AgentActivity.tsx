"use client";
/**
 * IDE-style live agentic activity feed inside an Ask Amber turn:
 * streams coordinator step progression, parallel sub-agent cards, specialist execution,
 * web grounding checks, visual cropping steps, and expandable per-agent findings.
 */
import { AlertCircle, Bot, CheckCircle2, ChevronDown, Cpu, Crop, FileSearch, Globe, Loader2 } from "lucide-react";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { Task, TaskContent, TaskTrigger } from "@/components/ai-elements/task";
import { MarkdownMessage } from "@/components/ask/MarkdownMessage";
import { Badge } from "@/components/ui/badge";
import type { ChatToolEvent } from "@/lib/api";

interface AgentActivityProps {
  inFlight: boolean;
  /** the answer failed or stopped early: the trace is not shown as completed */
  unfinished?: boolean;
  statusText?: string;
  statusHistory?: string[];
  thoughtText?: string;
  toolCalls?: ChatToolEvent[];
}

function toolIcon(tool: string, status: string) {
  if (status === "running") return <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" aria-hidden="true" />;
  if (status === "error") return <AlertCircle className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />;
  if (tool.startsWith("agent:")) return <Bot className="size-3.5 shrink-0 text-primary" aria-hidden="true" />;
  if (tool === "crop_evidence_image") return <Crop className="size-3.5 shrink-0 text-primary" aria-hidden="true" />;
  if (tool === "search_web" || tool === "read_web_urls") return <Globe className="size-3.5 shrink-0 text-primary" aria-hidden="true" />;
  if (tool === "run_specialist") return <Cpu className="size-3.5 shrink-0 text-primary" aria-hidden="true" />;
  if (tool === "inspect_document_page") return <FileSearch className="size-3.5 shrink-0 text-primary" aria-hidden="true" />;
  return <CheckCircle2 className="size-3.5 shrink-0 text-emerald-400" aria-hidden="true" />;
}

function toolDisplayName(tool: string): string {
  if (tool.startsWith("agent:")) return tool.slice(6).replace(/_/g, " ");
  return tool.replace(/_/g, " ");
}

export function AgentActivity({ inFlight, unfinished, statusText, statusHistory = [], thoughtText, toolCalls = [] }: AgentActivityProps) {
  const hasAny = inFlight || statusText || statusHistory.length > 0 || thoughtText || toolCalls.length > 0;
  if (!hasAny) return null;

  const agentCount = toolCalls.filter((t) => t.tool.startsWith("agent:")).length;
  const cropCount = toolCalls.filter((t) => t.tool === "crop_evidence_image" && t.status === "done").length;
  const runningCount = toolCalls.filter((t) => t.status === "running").length;

  const summaryBits: string[] = [];
  if (agentCount > 0) summaryBits.push(`${agentCount} ${agentCount === 1 ? "sub-agent" : "sub-agents"}`);
  if (toolCalls.length - agentCount > 0) {
    const others = toolCalls.length - agentCount;
    summaryBits.push(`${others} ${others === 1 ? "tool" : "tools"}`);
  }
  if (cropCount > 0) summaryBits.push(`${cropCount} ${cropCount === 1 ? "crop" : "crops"}`);

  const titleText = inFlight
    ? statusText || (runningCount > 0 ? `Running ${runningCount} parallel checks…` : "Working across agents and evidence…")
    : unfinished
      ? ["Stopped before finishing", ...summaryBits].join(" · ")
    : summaryBits.length > 0
      ? `Completed orchestration · ${summaryBits.join(" · ")}`
      : "Orchestration trace";

  return (
    <div>
      <Task defaultOpen={inFlight || toolCalls.length > 0}>
        <TaskTrigger title={titleText}>
          <button type="button" className="group flex w-full cursor-pointer items-center justify-between gap-2 text-left text-xs">
            <span className="flex min-w-0 items-center gap-2">
              {inFlight ? (
                <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" aria-hidden="true" />
              ) : unfinished ? (
                <AlertCircle className="size-3.5 shrink-0 text-warn" aria-hidden="true" />
              ) : (
                <CheckCircle2 className="size-3.5 shrink-0 text-emerald-400" aria-hidden="true" />
              )}
              {inFlight ? (
                <Shimmer as="span" className="truncate font-medium text-xs">
                  {titleText}
                </Shimmer>
              ) : (
                <span className="truncate font-medium text-foreground">{titleText}</span>
              )}
            </span>
            <ChevronDown className="size-3.5 shrink-0 text-muted-foreground transition-transform group-data-[state=open]:rotate-180" aria-hidden="true" />
          </button>
        </TaskTrigger>
        <TaskContent className="mt-2.5 space-y-2 border-l border-border/70 pl-3">
          {statusHistory.length > 0 && (
            <div className="space-y-1">
              {statusHistory.map((msg, idx) => (
                <div key={idx} className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <span className="size-1.5 shrink-0 rounded-full bg-primary/60" aria-hidden="true" />
                  <span>{msg}</span>
                </div>
              ))}
            </div>
          )}

          {thoughtText && (
            <div className="text-xs text-muted-foreground">
              <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground/80">Reasoning</p>
              <p className="whitespace-pre-wrap leading-relaxed">{thoughtText}</p>
            </div>
          )}

          {toolCalls.length > 0 && (
            <div className="divide-y divide-border/60" aria-label="Amber tool activity">
              {toolCalls.map((tc, idx) => {
                const isAgent = tc.tool.startsWith("agent:");
                const hasDetail = Boolean(tc.detail);
                const secs = typeof tc.latency_ms === "number" ? `${(tc.latency_ms / 1000).toFixed(1)}s` : null;
                return (
                  <details
                    key={tc.call_id ?? `${tc.tool}-${idx}`}
                    open={tc.status === "running"}
                    className="group/item py-1.5 text-xs"
                  >
                    <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
                      <span className="flex min-w-0 items-center gap-2">
                        {toolIcon(tc.tool, tc.status)}
                        <span className="truncate font-medium capitalize text-foreground">
                          {toolDisplayName(tc.tool)}
                        </span>
                        {isAgent && (
                          <Badge variant="outline" className="rounded px-1.5 py-0 font-normal text-[10px] text-muted-foreground">
                            sub-agent
                          </Badge>
                        )}
                        {tc.model_id && (
                          <span className="hidden truncate font-mono text-[10px] text-muted-foreground sm:inline">
                            {tc.model_id}
                          </span>
                        )}
                      </span>
                      <span className="flex shrink-0 items-center gap-1.5">
                        {secs && <span className="font-mono text-[10px] text-muted-foreground">{secs}</span>}
                        <Badge
                          variant={tc.status === "error" ? "destructive" : "secondary"}
                          className="rounded-full px-1.5 py-0 text-[10px] font-normal"
                        >
                          {tc.status}
                        </Badge>
                      </span>
                    </summary>
                    {hasDetail && (
                      <div
                        role="region"
                        aria-label={`${toolDisplayName(tc.tool)} output`}
                        tabIndex={0}
                        className="mt-2 max-h-96 overflow-y-auto pr-2 text-xs leading-relaxed break-words text-muted-foreground"
                      >
                        <MarkdownMessage text={tc.detail ?? ""} />
                      </div>
                    )}
                  </details>
                );
              })}
            </div>
          )}
        </TaskContent>
      </Task>
    </div>
  );
}
