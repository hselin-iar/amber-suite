"use client";
/**
 * A specialist agent in the working log, from its own recorded run: the card's face and timeline
 * from its events, and inside it the findings it came back with and every step it took. Route-level
 * hooks supply the data.
 */
import Link from "next/link";
import { useMemo } from "react";
import { AgentCard } from "@/components/ask/AgentCard";
import type { AgentFace } from "@/components/ask/AgentActivity";
import type { EvidenceTarget } from "@/components/ask/EvidencePane";
import { FindingsArtifact, type VerifierMap } from "@/components/ask/FindingsArtifact";
import { MarkdownMessage } from "@/components/ask/MarkdownMessage";
import { WorkLog } from "@/components/ask/WorkLog";
import { Loading } from "@/components/Notices";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { Envelope } from "@/contract";
import { agentRunView } from "@/lib/agent-run";
import { useResults } from "@/lib/api";
import { checkStatuses } from "@/lib/checks";
import { runHref, traceHref } from "@/lib/links";
import { useRunData } from "@/lib/run-data";

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const seconds = (ms: number) => (ms < 1000 ? `${ms} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`);

export function AgentRun({ runId, face, resultIds, onOpenEvidence }: {
  runId: string; face: AgentFace; resultIds: string[]; onOpenEvidence: (t: EvidenceTarget) => void;
}) {
  const data = useRunData(runId);
  const roots = useResults(resultIds).map((q) => q.data).filter((e): e is Envelope => e !== undefined);
  const { stream, state } = data;
  const view = useMemo(() => agentRunView(stream.events), [stream.events]);
  const recorded = stream.events.length > 0;
  const finished = stream.events.some((e) => e.kind === "run.finished");
  const running = recorded ? !finished : face.running;
  const status = running ? "running" : recorded ? state.status : face.failed ? "error" : "done";
  const found = [
    count(view.findings, "finding"),
    view.asks > 0 ? `${view.asks} for a person` : null,
    view.checks > 0 ? `${count(view.checks, "check")}${view.checksFailed ? `, ${view.checksFailed} failed` : ""}` : null,
  ].filter(Boolean).join(" · ");
  const line = !recorded
    ? stream.connection === "closed" ? "nothing recorded for this run" : "waiting for its first step"
    : running ? (view.doing ?? "starting") : found;

  const summary = roots.find((e) => e.run.run_id === runId)?.summary;
  const verifier: VerifierMap = {};
  for (const e of stream.events) {
    if (e.kind !== "verifier.result") continue;
    const pl = e.payload as { finding_id?: string; checks?: unknown };
    if (pl.finding_id) verifier[pl.finding_id] = { ...(verifier[pl.finding_id] ?? {}), ...checkStatuses(pl.checks) };
  }
  const rows = data.findings.length + data.unread.length;

  return (
    <AgentCard
      name={face.name}
      specialist={face.specialist}
      kind="Specialist agent"
      running={running}
      status={status}
      time={face.time}
      line={line}
      marks={view.marks}
      axis={view.spanMs ? ["0", seconds(view.spanMs)] : ["first", "last, in recorded order"]}
      markHref={(seq) => traceHref(runId, { step: seq })}
    >
      {!recorded ? (
        stream.connection === "closed"
          ? <p className="text-muted-foreground">Nothing recorded for this run.</p>
          : <Loading label="Waiting for the first recorded step" rows={1} />
      ) : (
        <section className="flex flex-col gap-3" aria-label={`Run ${runId}`}>
          {summary && <p className="max-w-[70ch] text-[13px] leading-relaxed text-foreground">{summary}</p>}
          <p className="flex flex-wrap gap-x-3 gap-y-1 text-muted-foreground">
            <span>Own run <code className="text-[10px]">{runId.slice(0, 14)}</code></span>
            {view.modelCalls > 0 && (
              <span>{view.models.map(([id, n]) => `${id} ×${n}`).join(", ")}</span>
            )}
            <span>{count(view.toolCalls, "tool call")}</span>
            {state.size && <span>{state.size} budget</span>}
          </p>
          <Tabs defaultValue={rows > 0 ? "found" : "steps"} className="gap-2">
            <TabsList variant="line" className="h-7">
              <TabsTrigger value="found" className="text-xs">Findings {rows}</TabsTrigger>
              <TabsTrigger value="steps" className="text-xs">Steps</TabsTrigger>
              {face.report && <TabsTrigger value="report" className="text-xs">Handed back</TabsTrigger>}
            </TabsList>
            <TabsContent value="found">
              {rows > 0
                ? <FindingsArtifact rows={data.findings} unread={data.unread} stale={state.stale} verifier={verifier} onOpenEvidence={onOpenEvidence} />
                : <p className="text-muted-foreground">{running ? "No finding recorded yet." : "This agent recorded no finding."}</p>}
            </TabsContent>
            <TabsContent value="steps">
              <WorkLog bare startOpen runId={runId} events={stream.events} state={state} />
            </TabsContent>
            {face.report && (
              <TabsContent value="report">
                <div role="region" aria-label={`${face.name} output`} tabIndex={0} className="max-h-72 overflow-y-auto pr-2 leading-relaxed break-words text-muted-foreground">
                  <MarkdownMessage text={face.report} />
                </div>
              </TabsContent>
            )}
          </Tabs>
          <p className="flex gap-3 text-[11px] text-muted-foreground">
            <Link className="hover:text-foreground hover:underline" href={runHref(runId)}>Full run view</Link>
            <Link className="hover:text-foreground hover:underline" href={traceHref(runId)}>Trace</Link>
          </p>
        </section>
      )}
    </AgentCard>
  );
}
