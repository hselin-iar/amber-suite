"use client";
/**
 * One run inside an Ask Amber thread, rendered as Amber's response: the plan as painted lines,
 * each specialist's recorded work, gates and open items raised inline, findings with their
 * sources, a summary once the run finished, and a replay scrubber that rewinds the whole response.
 * Data comes from the run's stream, its folded state and its stored results (route-level hooks).
 */
import { ArrowUpRight, ListTree, SquareArrowOutUpRight } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import type { Envelope } from "@/contract";
import { Gates, type GateView } from "@/components/ask/Gates";
import { fmtMs, WorkLog } from "@/components/ask/WorkLog";
import { BudgetBar } from "@/components/BudgetBar";
import { FindingBoard, type VerifierMap } from "@/components/FindingBoard";
import { LinePlan } from "@/components/LinePlan";
import { LocateTimeline } from "@/components/LocateTimeline";
import { ItemContext } from "@/components/ItemContext";
import { NeedsYouInbox } from "@/components/NeedsYouInbox";
import { Loading } from "@/components/Notices";
import { ReplayScrubber } from "@/components/ReplayScrubber";
import { StatusChip } from "@/components/StatusChip";
import { postControl, useResults } from "@/lib/api";
import { evidenceHref, runHref, traceHref } from "@/lib/links";
import { locatePlan } from "@/lib/plan-lines";
import { useRunData } from "@/lib/run-data";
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
}

export function RunTurn(p: RunTurnProps) {
  const { runId } = p;
  const [atSeq, setAtSeq] = useState<number | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const data = useRunData(runId, atSeq);
  const roots = useResults(p.resultIds).map((q) => q.data).filter((e): e is Envelope => e !== undefined);
  const { stream, state, live } = data;
  const visible = useMemo(() => (atSeq === null ? stream.events : stream.events.filter((e) => e.seq <= atSeq)), [stream.events, atSeq]);
  const plan = useMemo(() => locatePlan(visible, state), [visible, state]);
  const finished = visible.some((e) => e.kind === "run.finished");
  const streaming = atSeq === null && !finished && stream.connection !== "closed";
  const root = roots.find((e) => e.run.run_id === runId) ?? null;

  const gates: GateView[] = useMemo(() => {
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
  }, [root, data.envelopes, p.verdicts]);

  const verifier: VerifierMap = {};
  for (const e of visible) {
    if (e.kind !== "verifier.result") continue;
    const pl = e.payload as { finding_id?: string; checks?: Record<string, string> };
    if (pl.finding_id) verifier[pl.finding_id] = { ...(verifier[pl.finding_id] ?? {}), ...(pl.checks ?? {}) };
  }
  const llm = visible.filter((e) => e.kind === "llm.call").map((e) => e.payload as { model_id?: string; location?: string; latency_ms?: number; cost_estimate?: unknown });
  const models = [...new Set(llm.map((c) => `${c.model_id ?? "?"} (${String(c.location ?? "?").toLowerCase()})`))];
  const latency = llm.reduce((n, c) => n + (c.latency_ms ?? 0), 0);
  const egress = visible.filter((e) => e.kind === "egress.decision");
  const denied = egress.filter((e) => String((e.payload as Record<string, unknown>).decision) !== "allow").length;
  const items = data.inbox.filter((i) => i.reason_code !== POLICY);
  const budgetNode = Object.values(state.nodes).find((n) => n.budget_remaining === state.budget_remaining);
  const cap = (budgetNode?.budget_max ?? {}) as Record<string, number | undefined>;
  const firstEvidence = data.findings.find((r) => r.evidence.length > 0);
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

  if (stream.events.length === 0) {
    return (
      <section className="turn" aria-label={`Run ${runId}`}>
        {stream.connection === "closed"
          ? <p className="note">No events for <span className="mono">{runId}</span>: the API has no run with this id, or it is not reachable.</p>
          : <Loading label={`Waiting for ${runId}'s events`} rows={2} />}
      </section>
    );
  }

  return (
    <section className="turn" aria-label={`Run ${runId}`} data-live={streaming || undefined}>
      <div className="turn-main">
        <header className="turn-head">
          <Link href={runHref(runId)} className="mono turn-id">{runId}</Link>
          <StatusChip status={state.paused ? "paused" : state.status} />
          {streaming && <span className="live-dot" aria-label="streaming" />}
          <span className="turn-meta">
            {p.continued ? "continued · " : ""}{state.size ?? "size ?"} · {state.mode ?? "mode ?"} · seq {state.last_seq}{elapsed > 0 ? ` · ${fmtMs(elapsed)}` : ""}
            {atSeq !== null && <strong> · replaying at seq {atSeq}</strong>}
          </span>
        </header>

        <div className="turn-plan">
          <LinePlan plan={plan} selected={selected} onSelect={(n) => setSelected((cur) => (cur === n ? null : n))} />
        </div>

        <WorkLog runId={runId} events={visible} state={state} />

        {(gates.length > 0 || items.length > 0) && (
          <section className="turn-block" aria-label="Needs you">
            <h3 className="turn-h">Needs you</h3>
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
                items={items}
                itemLink={(item) => <ItemContext runId={item.run_id} findingIds={item.finding_ids} envelopes={data.envelopes} showRun={false} />}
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
          <section className="turn-block" aria-label="Findings">
            <h3 className="turn-h">Findings <span className="note">every answer beside the page it cites</span></h3>
            {data.loadingResults && data.findings.length === 0 && data.unread.length === 0
              ? <Loading label="Loading results" rows={2} />
              : <FindingBoard rows={data.findings} unread={data.unread} stale={state.stale} verifier={verifier} />}
          </section>
        )}

        <section className="turn-block turn-timeline" aria-label="Timeline">
          <h3 className="turn-h">Timeline <span className="note">one time scale for every specialist · drag the replay to rewind this response</span></h3>
          <LocateTimeline runId={runId} plan={plan} live={streaming} selected={selected} />
          <div className="turn-replay">
            <ReplayScrubber events={stream.events} value={atSeq} onChange={setAtSeq} />
          </div>
        </section>

        {finished && (
          <section className="turn-summary" aria-label="Run summary">
            <div className="turn-summary-head">
              <StatusChip status={state.status} />
              <span className="note">{root ? "summary the coordinator recorded" : "the run finished"}</span>
            </div>
            {root && <p className="turn-summary-text">{root.summary}</p>}
            <div className="turn-links">
              <Link className="btn" href={runHref(runId)}><SquareArrowOutUpRight size={15} aria-hidden="true" /> Full run view</Link>
              <Link className="btn" href={traceHref(runId)}><ListTree size={15} aria-hidden="true" /> Trace</Link>
              {firstEvidence && (
                <Link className="btn" href={evidenceHref(firstEvidence.resultId, firstEvidence.evidence[0]!, firstEvidence.finding.finding_id)}>
                  <ArrowUpRight size={15} aria-hidden="true" /> First cited source
                </Link>
              )}
            </div>
          </section>
        )}

      </div>

      <aside className="turn-side" aria-label="Run readings">
        <dl className="readings">
          <div><dt>events</dt><dd><Link href={traceHref(runId)}>{state.last_seq}</Link></dd></div>
          <div><dt>steps</dt><dd><Link href={traceHref(runId, { kind: "step" })}>{state.counts.steps}</Link></dd></div>
          <div><dt>tool calls</dt><dd><Link href={traceHref(runId, { kind: "tool" })}>{state.counts.tool_calls}</Link></dd></div>
          <div><dt>model calls</dt><dd><Link href={traceHref(runId, { kind: "llm" })}>{state.counts.llm_calls}</Link></dd></div>
        </dl>
        <div className="side-sec">
          <h4>Models</h4>
          {llm.length === 0
            ? <p className="note">No model call recorded: this run was code only.</p>
            : <p className="note">{models.join(", ")} · {latency} ms · {llm.every((c) => c.cost_estimate != null) ? "cost recorded" : "cost not estimated"}</p>}
        </div>
        <div className="side-sec">
          <h4>Budget left</h4>
          <BudgetBar label="tools" remaining={state.budget_remaining?.tools} max={cap.tools} />
          <BudgetBar label="tokens" remaining={state.budget_remaining?.tokens} max={cap.tokens} />
        </div>
        <div className="side-sec">
          <h4>Profile and egress</h4>
          <p className="note">
            profile <span className="mono">{state.profile?.id ?? "not recorded"}</span> ·{" "}
            {egress.length === 0 ? "no gated call recorded" : `${egress.length} gated call${egress.length === 1 ? "" : "s"}, ${denied} denied`}
          </p>
          <Link href="/deployment" className="note-link">Egress and profile <ArrowUpRight size={12} aria-hidden="true" /></Link>
        </div>
      </aside>
    </section>
  );
}
