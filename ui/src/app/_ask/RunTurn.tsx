"use client";
/**
 * One run inside a thread, rendered as Amber's reply. Answer first: a short status line (the
 * coordinator's recorded summary once the run finished), then the plan as it is worked, what
 * needs the handler, and the findings with their sources. The timeline and replay are one tab
 * away, never on screen together with the answer. Data comes from the run's stream, its folded
 * state and its stored results (route-level hooks).
 */
import { checkStatuses } from "@/lib/checks";
import { CircleGauge, ListTree, SquareArrowOutUpRight } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Checkpoint, CheckpointIcon } from "@/components/ai-elements/checkpoint";
import { Context, ContextContent, ContextContentBody, ContextContentHeader, ContextTrigger } from "@/components/ai-elements/context";
import { Sources, SourcesContent, SourcesTrigger } from "@/components/ai-elements/sources";
import type { EvidenceTarget } from "@/components/ask/EvidencePane";
import { FindingsArtifact, type VerifierMap } from "@/components/ask/FindingsArtifact";
import { Gates, type GateView } from "@/components/ask/Gates";
import { fmtMs, nodeBlocks, WorkLog } from "@/components/ask/WorkLog";
import { ItemContext } from "@/components/ItemContext";
import { LocateTimeline } from "@/components/LocateTimeline";
import { asksSomething, NeedsYouInbox } from "@/components/NeedsYouInbox";
import { Loading } from "@/components/Notices";
import { ReplayScrubber } from "@/components/ReplayScrubber";
import { StatusChip } from "@/components/StatusChip";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { Envelope } from "@/contract";
import { postControl, useResults, uploadDocument } from "@/lib/api";
import { runHref, traceHref } from "@/lib/links";
import { locatePlan } from "@/lib/plan-lines";
import { inboxItemsOf, useRunData } from "@/lib/run-data";
import { specialistLabel } from "@/lib/specialists";
import { resumeRun } from "@/lib/sse";

const POLICY = "POLICY_DECISION_NEEDED";
type Verdict = "released" | "denied";

export interface RunTurnProps {
  runId: string;
  /** the thread's own stored results (the root package the API answered with) */
  resultIds: string[];
  verdicts: Record<string, Verdict>;
  onVerdict: (handoffId: string, verdict: Verdict) => void;
  /** set on the thread's latest run: re-call the same request once its gates are decided */
  onContinue?: () => void;
  continuing?: boolean;
  requestId?: string;
  /** "continued" when this run is the re-call of an earlier one in the thread */
  continued?: boolean;
  onOpenEvidence?: (t: EvidenceTarget) => void;
}

export function RunTurn(p: RunTurnProps) {
  const { runId } = p;
  const [atSeq, setAtSeq] = useState<number | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState("answer");
  const data = useRunData(runId, atSeq);
  const roots = useResults(p.resultIds).map((q) => q.data).filter((e): e is Envelope => e !== undefined);
  const { stream, state, live } = data;
  const visible = useMemo(() => (atSeq === null ? stream.events : stream.events.filter((e) => e.seq <= atSeq)), [stream.events, atSeq]);
  const plan = useMemo(() => locatePlan(visible, state), [visible, state]);
  const finished = visible.some((e) => e.kind === "run.finished");
  const streaming = atSeq === null && !finished && stream.connection !== "closed";
  const root = roots.find((e) => e.run.run_id === runId) ?? null;
  const openEvidence = p.onOpenEvidence ?? (() => undefined);

  const gates: GateView[] = (() => {
    const envs = root ? [root] : data.envelopes;
    const seen = new Set<string>();
    return envs.flatMap((env) =>
      env.open_items
        .filter((o) => o.reason_code === POLICY)
        .flatMap((o) => {
          const hid = o.needed.split(" ").pop() ?? "";
          if (!hid.startsWith("H-") || seen.has(hid)) return [];
          seen.add(hid);
          return [{ handoffId: hid, question: o.question, verdict: p.verdicts[hid] ?? null }];
        }),
    );
  })();

  const verifier: VerifierMap = {};
  for (const e of visible) {
    if (e.kind !== "verifier.result") continue;
    const pl = e.payload as { finding_id?: string; checks?: unknown };
    if (pl.finding_id) verifier[pl.finding_id] = { ...(verifier[pl.finding_id] ?? {}), ...checkStatuses(pl.checks) };
  }
  const llm = visible.filter((e) => e.kind === "llm.call").map((e) => e.payload as { model_id?: string; location?: string; latency_ms?: number });
  const models = [...new Set(llm.map((c) => `${c.model_id ?? "unknown model"} (${String(c.location ?? "?").toLowerCase()})`))];
  const egress = visible.filter((e) => e.kind === "egress.decision");
  const denied = egress.filter((e) => String((e.payload as Record<string, unknown>).decision) !== "allow").length;
  // the root package's result is not announced by a finding, yet it may hold an item's question
  const items = inboxItemsOf(runId, stream.events, live, [...data.envelopes, ...roots]).filter((i) => i.reason_code !== POLICY && asksSomething(i));
  const openItems = items.filter((i) => i.state === "open").length;
  const waitingGates = gates.filter((g) => g.verdict === null).length;
  const budgetNode = Object.values(state.nodes).find((n) => n.budget_remaining === state.budget_remaining);
  const cap = (budgetNode?.budget_max ?? {}) as Record<string, number | undefined>;
  const tokensMax = cap.tokens ?? 0;
  const tokensLeft = state.budget_remaining?.tokens ?? tokensMax;
  const blocks = nodeBlocks(visible, state);
  const doneTasks = blocks.filter((b) => !["planned", "running", "pending"].includes(b.status)).length;
  const docs = [...new Set(data.findings.flatMap((r) => r.evidence.map((ev) => ev.document_id).filter((d): d is string => Boolean(d))))];
  const elapsed = (() => {
    const a = Date.parse(visible[0]?.ts ?? ""), b = Date.parse(visible[visible.length - 1]?.ts ?? "");
    return Number.isFinite(a) && Number.isFinite(b) && b > a ? b - a : 0;
  })();

  const verdict = async (hid: string, cmd: "approve_handoff" | "deny_handoff") => {
    const res = await postControl({ command: cmd, run_id: runId, args: { handoff_id: hid } });
    const already = /already (released|denied)/.exec(res.reason ?? "");
    if (res.state === "applied") p.onVerdict(hid, cmd === "approve_handoff" ? "released" : "denied");
    else if (already) p.onVerdict(hid, already[1] as Verdict);
    resumeRun(runId);
    return res;
  };

  const status = state.paused ? "paused" : state.status;
  const headline = finished
    ? root?.summary
      ? root.summary
      : status === "needs_human"
        ? "The run stopped to ask you before going further."
        : "The run finished."
    : streaming
      ? `Working: ${doneTasks} of ${blocks.length} specialist task${blocks.length === 1 ? "" : "s"} finished.`
      : "The run stopped streaming before it finished.";
  const asks = waitingGates + openItems;

  return (
    <section className="turn flex flex-col gap-4" aria-label={`Run ${runId}`} data-live={streaming || undefined}>
      {p.continued && (
        <Checkpoint className="text-xs">
          <CheckpointIcon aria-hidden="true" />
          <span className="shrink-0 px-1">Continued after your decisions</span>
        </Checkpoint>
      )}
      {stream.events.length === 0 ? (
        stream.connection === "closed"
          ? <p className="text-sm text-muted-foreground">Nothing recorded for this run. The server has no run with this id, or it is not reachable.</p>
          : <Loading label="Waiting for the first recorded step" rows={2} />
      ) : (
        <Tabs value={tab} onValueChange={setTab} className="gap-4">
          <div className="flex flex-col gap-3" data-testid="turn-summary">
            <div className="flex flex-wrap items-center gap-2">
              <StatusChip status={status} />
              {streaming && <span className="live-dot size-2 animate-pulse rounded-full bg-primary" aria-label="live" />}
              {asks > 0 && <span className="text-xs font-medium text-warn">{asks} decision{asks === 1 ? "" : "s"} need you below</span>}
              <span className="ml-auto flex items-center gap-1">
                <Context usedTokens={Math.max(0, tokensMax - tokensLeft)} maxTokens={tokensMax}>
                  <ContextTrigger asChild>
                    <Button variant="ghost" size="sm" className="h-7 gap-1 px-2 text-xs text-muted-foreground" aria-label="Run readings">
                      <CircleGauge className="size-3.5" aria-hidden="true" /> {state.counts.steps} steps · {state.counts.tool_calls} tool calls
                    </Button>
                  </ContextTrigger>
                  <ContextContent align="end" className="w-72">
                    {tokensMax > 0 ? <ContextContentHeader /> : <div className="p-3 text-xs text-muted-foreground">No token budget recorded for this run.</div>}
                    <ContextContentBody className="flex flex-col gap-2 text-xs">
                      <dl className="readings grid grid-cols-2 gap-x-3 gap-y-1">
                        <dt className="text-muted-foreground">Recorded events</dt><dd><Link className="hover:underline" href={traceHref(runId)}>{state.last_seq}</Link></dd>
                        <dt className="text-muted-foreground">Steps</dt><dd><Link className="hover:underline" href={traceHref(runId, { kind: "step" })}>{state.counts.steps}</Link></dd>
                        <dt className="text-muted-foreground">Tool calls</dt><dd><Link className="hover:underline" href={traceHref(runId, { kind: "tool" })}>{state.counts.tool_calls}</Link></dd>
                        <dt className="text-muted-foreground">Model calls</dt><dd><Link className="hover:underline" href={traceHref(runId, { kind: "llm" })}>{state.counts.llm_calls}</Link></dd>
                        <dt className="text-muted-foreground">Tool budget left</dt><dd>{state.budget_remaining?.tools ?? "not recorded"}{cap.tools ? ` of ${cap.tools}` : ""}</dd>
                        <dt className="text-muted-foreground">Elapsed</dt><dd>{elapsed > 0 ? fmtMs(elapsed) : "not recorded"}</dd>
                      </dl>
                      <p className="text-muted-foreground">
                        {models.length === 0 ? "No model was called: this run was code only." : `Models: ${models.join(", ")}.`}{" "}
                        Profile {state.profile?.id ?? "not recorded"}; {egress.length === 0 ? "no outside call recorded" : `${egress.length} outside call${egress.length === 1 ? "" : "s"} checked, ${denied} refused`}.
                      </p>
                    </ContextContentBody>
                  </ContextContent>
                </Context>
              </span>
            </div>
            <p className="turn-summary-text text-[15px] leading-relaxed">{headline}</p>
            {root && finished && <p className="text-xs text-muted-foreground">Summary as the coordinator recorded it.</p>}
            {docs.length > 0 && (
              <Sources className="mb-0 text-muted-foreground">
                <SourcesTrigger count={docs.length}>
                  <span className="text-xs font-medium">Cites {docs.length} document{docs.length === 1 ? "" : "s"}</span>
                </SourcesTrigger>
                <SourcesContent className="mt-2">
                  {docs.map((d) => <span key={d} className="font-mono text-xs">{d}</span>)}
                </SourcesContent>
              </Sources>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <TabsList className="h-8">
                <TabsTrigger value="answer" className="text-xs">Answer</TabsTrigger>
                <TabsTrigger value="timeline" className="text-xs">Timeline and replay</TabsTrigger>
              </TabsList>
              <span className="ml-auto flex gap-1">
                <Button asChild variant="ghost" size="sm" className="h-8 text-xs text-muted-foreground">
                  <Link href={runHref(runId)}><SquareArrowOutUpRight className="size-3.5" aria-hidden="true" /> Full run view</Link>
                </Button>
                <Button asChild variant="ghost" size="sm" className="h-8 text-xs text-muted-foreground">
                  <Link href={traceHref(runId)}><ListTree className="size-3.5" aria-hidden="true" /> Trace</Link>
                </Button>
              </span>
            </div>
            {atSeq !== null && <p className="text-xs text-warn" role="status">Replaying: showing the run as it stood at step {atSeq}. Return to live on the Timeline tab.</p>}
          </div>

          <TabsContent value="answer" className="flex flex-col gap-4">
            <WorkLog runId={runId} events={visible} state={state} live={streaming} />

            {(gates.length > 0 || items.length > 0) && (
              <section className="flex flex-col gap-3" aria-label="Needs you">
                <h3 className="text-sm font-medium">Needs you</h3>
                {gates.length > 0 && (
                  <Gates
                    gates={gates}
                    onVerdict={verdict}
                    onContinue={live.status === "needs_human" ? p.onContinue : undefined}
                    continuing={p.continuing}
                    requestId={p.requestId}
                  />
                )}
                {items.length > 0 && (
                  <NeedsYouInbox
                    onUpload={(file) => uploadDocument(file)}
                    items={items}
                    itemLink={(item) => <ItemContext runId={item.run_id} findingIds={item.finding_ids} envelopes={[...data.envelopes, ...roots]} showRun={false} />}
                    onAnswer={async (item, answer) => {
                      const res = await postControl({ command: "answer_open_item", run_id: item.run_id, args: { open_item_id: item.open_item_id, answer } });
                      resumeRun(item.run_id);
                      return res;
                    }}
                  />
                )}
              </section>
            )}

            {state.findings.length > 0 && (
              data.loadingResults && data.findings.length === 0 && data.unread.length === 0
                ? <Loading label="Loading the findings" rows={2} />
                : <FindingsArtifact rows={data.findings} unread={data.unread} stale={state.stale} verifier={verifier} onOpenEvidence={openEvidence} />
            )}
          </TabsContent>

          <TabsContent value="timeline" className="turn-timeline flex flex-col gap-3">
            <p className="text-xs text-muted-foreground">Every specialist on one time scale. Drag the replay to rewind this reply to any recorded step.</p>
            <LocateTimeline runId={runId} plan={plan} live={streaming} selected={selected} />
            <ReplayScrubber events={stream.events} value={atSeq} onChange={setAtSeq} />
            <div className="sr-only" aria-live="polite">{selected ? `Selected ${selected}` : ""}</div>
            {plan.lanes.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {plan.lanes.map((l) => (
                  <Button key={l.nodeId} variant={selected === l.nodeId ? "secondary" : "ghost"} size="sm" className="h-7 text-xs"
                    onClick={() => setSelected((cur) => (cur === l.nodeId ? null : l.nodeId))}>
                    Highlight {specialistLabel(l.specialist)}
                  </Button>
                ))}
              </div>
            )}
          </TabsContent>
        </Tabs>
      )}
    </section>
  );
}
