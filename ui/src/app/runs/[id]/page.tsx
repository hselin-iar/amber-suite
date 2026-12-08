"use client";
/** One run, live: controls, replay, the call plan as a graph, findings, open items, panels. */
import { checkStatuses } from "@/lib/checks";
import { ListTree } from "lucide-react";
import { FindingBoard, type VerifierMap } from "@/components/FindingBoard";
import { SitRep, SpecialistMark, type SitCell } from "@/components/Intel";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { BudgetBar } from "@/components/BudgetBar";
import { ControlBar, type PendingGate } from "@/components/ControlBar";
import { ContinueAnswers } from "@/components/ContinueAnswers";
import { ItemContext } from "@/components/ItemContext";
import { continueWith } from "@/lib/answers";
import { WorkLog } from "@/components/ask/WorkLog";
import { LocateTimeline } from "@/components/LocateTimeline";
import { asksSomething, NeedsYouInbox } from "@/components/NeedsYouInbox";
import { Empty, Loading } from "@/components/Notices";
import { ReplayScrubber } from "@/components/ReplayScrubber";
import { StatusChip } from "@/components/StatusChip";
import { postControl, uploadDocument } from "@/lib/api";
import { evidenceHref, traceHref } from "@/lib/links";
import { locatePlan } from "@/lib/plan-lines";
import { useRunData } from "@/lib/run-data";
import { resumeRun } from "@/lib/sse";
import { panelFor } from "@/panels";

export default function RunPage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading run" /></main>}>
      <RunView />
    </Suspense>
  );
}

function RunView() {
  const { id } = useParams<{ id: string }>();
  const runId = decodeURIComponent(id);
  const params = useSearchParams();
  const [atSeq, setAtSeq] = useState<number | null>(null);
  const data = useRunData(runId, atSeq);
  const { stream, state, live } = data;
  const selectedNode = params.get("node");

  const gates: PendingGate[] = data.envelopes.flatMap((env) =>
    env.open_items
      .filter((o) => o.reason_code === "POLICY_DECISION_NEEDED" && live.open_items[o.open_item_id]?.state !== "answered")
      .map((o) => ({ handoff_id: o.needed.split(" ").pop() ?? "", label: o.question }))
      .filter((g) => g.handoff_id.startsWith("H-")),
  );
  // `budget_remaining` is the latest node's; its cap is that node's `budget_max`, not the size table
  const budgetNode = Object.values(state.nodes).find((n) => n.budget_remaining === state.budget_remaining);
  const nodeCap = budgetNode && Object.keys(budgetNode.budget_max).length > 0 ? budgetNode.budget_max : undefined;
  const budgetMax =
    nodeCap ??
    (state.budgets && state.size ? (state.budgets[state.size] as Record<string, unknown> | undefined) : undefined) ??
    {};
  const visible = useMemo(
    () => (atSeq === null ? stream.events : stream.events.filter((e) => e.seq <= atSeq)),
    [stream.events, atSeq],
  );
  const plan = useMemo(() => locatePlan(visible, state), [visible, state]);
  const finished = visible.some((e) => e.kind === "run.finished");
  const isLive = atSeq === null && stream.connection === "open" && !finished;

  const verifier: VerifierMap = {};
  const tally = { pass: 0, fail: 0, skip: 0 };
  for (const e of visible) {
    if (e.kind !== "verifier.result") continue;
    const p = e.payload as { finding_id?: string; checks?: unknown };
    const checks = checkStatuses(p.checks);
    for (const v of Object.values(checks)) {
      if (v === "pass") tally.pass += 1;
      else if (v === "fail") tally.fail += 1;
      else tally.skip += 1;
    }
    if (p.finding_id) verifier[p.finding_id] = { ...(verifier[p.finding_id] ?? {}), ...checks };
  }
  const llm = visible.filter((e) => e.kind === "llm.call").map((e) => e.payload as { model_id?: string; provider?: string; location?: string; latency_ms?: number; cost_estimate?: unknown });
  const models = [...new Set(llm.map((c) => c.model_id ?? "?"))];
  const locations = [...new Set(llm.map((c) => c.location ?? "?"))];
  const latency = llm.reduce((n, c) => n + (c.latency_ms ?? 0), 0);
  const costed = llm.length > 0 && llm.every((c) => c.cost_estimate !== null && c.cost_estimate !== undefined);
  const bands = { high: 0, medium: 0, low: 0 };
  const sev = { blocking: 0, review: 0, info: 0 };
  for (const r of data.findings) {
    bands[r.finding.confidence.band] += 1;
    sev[r.finding.severity] += 1;
  }
  const asked = new Set(data.inbox.filter(asksSomething).map((i) => i.open_item_id));
  const openNow = Object.entries(state.open_items).filter(([id, o]) => o.state === "open" && asked.has(id)).map(([, o]) => o);
  const blockingNow = openNow.filter((o) => o.blocking).length;
  const cells: SitCell[] = [
    {
      id: "needs-you", label: "Needs you", value: openNow.length, unit: openNow.length === 1 ? "open item" : "open items",
      status: blockingNow > 0 ? "blocking" : openNow.length > 0 ? "open" : "ok",
      statusLabel: blockingNow > 0 ? `${blockingNow} blocking` : openNow.length > 0 ? "none blocking" : "nothing waiting",
      sub: Object.values(state.handoffs).some((h) => h.state === "requested") ? "A handoff gate is waiting for your release" : "Answers are recorded as decisions",
    },
    {
      id: "findings", label: "Findings", value: data.findings.length || new Set(state.findings).size, unit: "recorded",
      status: sev.blocking > 0 ? "blocking" : sev.review > 0 ? "review" : "info",
      statusLabel: sev.blocking > 0 ? `${sev.blocking} blocking` : sev.review > 0 ? `${sev.review} to review` : "none to review",
      sub: `${sev.blocking} blocking · ${sev.review} review · ${sev.info} info`,
    },
    {
      id: "confidence", label: "Confidence", value: bands.high, unit: "high",
      sub: `${bands.medium} medium · ${bands.low} low, as each finding recorded it`,
    },
    {
      id: "verifier", label: "Verifier V1–V5", value: tally.pass, unit: "checks passed",
      status: tally.fail > 0 ? "fail" : tally.pass + tally.skip > 0 ? "pass" : "skipped",
      statusLabel: tally.fail > 0 ? `${tally.fail} failed` : tally.pass + tally.skip > 0 ? "none failed" : "none recorded",
      sub: `${tally.fail} failed · ${tally.skip} skipped, per claim as recorded`,
    },
    {
      id: "model", label: "Model calls", value: live.counts.llm_calls, unit: llm.length > 0 ? locations.join(" + ").toLowerCase() : undefined,
      sub: llm.length > 0
        ? <>{models.slice(0, 2).join(", ")}{models.length > 2 ? ` +${models.length - 2}` : ""} · {latency} ms · {costed ? "cost recorded" : "cost not estimated"}</>
        : "No model call recorded (code only)",
    },
  ];

  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1 className="font-mono">{runId}</h1>
          <p className="sub">
            {state.size ?? "size not planned yet"} · {state.mode ?? "mode not recorded"} · profile{" "}
            {state.profile?.id ?? "not recorded"} · stream {stream.connection}
            {atSeq !== null && <> · <strong>replaying at seq {atSeq}</strong></>}
          </p>
        </div>
        <div className="tools">
          <Link className="btn" href={traceHref(runId, selectedNode ? { node: selectedNode } : {})}>
            <ListTree size={15} aria-hidden="true" /> Trace
          </Link>
        </div>
      </header>

      {stream.events.length === 0 ? (
        stream.connection === "closed" ? (
          <div className="sheet"><Empty title="No events for this run.">The API has no run with this id, or it is not reachable.</Empty></div>
        ) : (
          <Loading label="Waiting for the run's events" rows={4} />
        )
      ) : (
        <>
          <SitRep label="Run situation" cells={cells} />
          <ControlBar
            runId={runId}
            state={live}
            gates={gates}
            onCommand={async (req) => {
              const res = await postControl(req);
              resumeRun(runId);
              return res;
            }}
          />
          <ReplayScrubber events={stream.events} value={atSeq} onChange={setAtSeq} />
          <section aria-labelledby="graph-h" className="run-plan">
            <h2 id="graph-h" className="sr-only">Plan</h2>
            <WorkLog runId={runId} events={visible} state={state} live={isLive} />
          </section>
          <div className="split">
            <div className="stack">
              <section aria-labelledby="timeline-h">
                <div className="section-head">
                  <h2 id="timeline-h">Timeline</h2>
                  <span className="note">every mark is a recorded event · open one to see it in the trace</span>
                </div>
                <LocateTimeline runId={runId} plan={plan} live={isLive} selected={selectedNode} />
              </section>
              <FindingsSection data={data} stale={state.stale} verifier={verifier} count={data.findings.length || new Set(state.findings).size} />
              <section aria-labelledby="items-h" id="open-items">
                <div className="section-head"><h2 id="items-h">Open items</h2></div>
                <ContinueAnswers />
                <NeedsYouInbox
                  onUpload={(file) => uploadDocument(file)}
                  items={data.inbox}
                  initialOpen={params.get("item")}
                  itemLink={(item) => <ItemContext runId={item.run_id} findingIds={item.finding_ids} envelopes={data.envelopes} showRun={false} />}
                  onAnswer={async (item, answer) => {
                    const res = await postControl({
                      command: "answer_open_item",
                      run_id: item.run_id,
                      args: { open_item_id: item.open_item_id, answer },
                    });
                    resumeRun(item.run_id);
                    if (res.state === "applied") continueWith(item, answer);
                    return res;
                  }}
                />
              </section>
              {data.envelopes.map((env) => {
                const panel = panelFor(env.specialist.id);
                if (!panel) return null;
                const Panel = panel.component;
                return (
                  <section key={env.result_id} aria-label={panel.title}>
                    <div className="section-head panel-head">
                      <SpecialistMark id={env.specialist.id} />
                      <h2>{panel.title}</h2>
                      <StatusChip status={env.status} />
                      <span className="note mono">{env.result_id}</span>
                    </div>
                    <p className="note panel-summary">{env.summary}{env.model_runtime ? ` · ${env.model_runtime.location} ${env.model_runtime.model}` : " · code only"} · {env.run.duration_ms} ms · cost {env.run.cost_estimate ?? "not estimated"}{env.review.status !== "NOT_REQUIRED" ? ` · review ${env.review.status.toLowerCase()}` : ""}</p>
                    <Panel envelope={env} events={stream.events} state={state} runEnvelopes={data.envelopes}
                      evidenceHref={(evId, fid) => {
                        const ev = env.evidence.find((e) => e.evidence_id === evId);
                        return ev ? evidenceHref(env.result_id, ev, fid) : null;
                      }} />
                  </section>
                );
              })}
            </div>
            <aside className="stack">
              <section className="side-card" aria-label="Recorded">
                <h3>Recorded{isLive && <span className="live-dot" aria-label="streaming" />}</h3>
                <dl className="readings">
                  <div><dt>events</dt><dd><Link href={traceHref(runId)}>{state.last_seq}</Link></dd></div>
                  <div><dt>steps</dt><dd><Link href={traceHref(runId, { kind: "step" })}>{state.counts.steps}</Link></dd></div>
                  <div><dt>tool calls</dt><dd><Link href={traceHref(runId, { kind: "tool" })}>{state.counts.tool_calls}</Link></dd></div>
                  <div><dt>model calls</dt><dd><Link href={traceHref(runId, { kind: "llm" })}>{state.counts.llm_calls}</Link></dd></div>
                  <div className="wide"><dt>tokens in · out</dt><dd><Link href={traceHref(runId, { kind: "llm" })}>{state.counts.tokens_in.toLocaleString()} · {state.counts.tokens_out.toLocaleString()}</Link></dd></div>
                </dl>
              </section>
              <section className="side-card" aria-label="Budget">
                <h3>Budget left{budgetNode?.specialist ? <span className="note"> · {budgetNode.specialist}</span> : null}</h3>
                <BudgetBar label="tools" remaining={state.budget_remaining?.tools} max={budgetMax.tools as number | undefined} />
                <BudgetBar label="tokens" remaining={state.budget_remaining?.tokens} max={budgetMax.tokens as number | undefined} />
              </section>
              <section className="side-card" aria-label="Handoffs">
                <h3>Handoffs</h3>
                {Object.keys(state.handoffs).length === 0 ? (
                  <p className="note">None requested.</p>
                ) : (
                  <ul className="plain">
                    {Object.entries(state.handoffs).map(([k, h]) => (
                      <li key={k}><StatusChip status={h.state} /> {h.reason_code} → {h.target_specialist}</li>
                    ))}
                  </ul>
                )}
              </section>
              <section className="side-card" aria-label="Controls recorded">
                <h3>Controls</h3>
                {Object.keys(state.controls).length === 0 ? (
                  <p className="note">No control commands on this run.</p>
                ) : (
                  <ul className="plain">
                    {Object.entries(state.controls).map(([k, c]) => (
                      <li key={k} title={c.reason ?? undefined}><StatusChip status={c.state} /> {c.command}</li>
                    ))}
                  </ul>
                )}
              </section>
            </aside>
          </div>
        </>
      )}
    </main>
  );
}

function FindingsSection({ data, stale, verifier, count }: {
  data: ReturnType<typeof useRunData>; stale: string[]; verifier: VerifierMap; count: number;
}) {
  return (
    <section aria-labelledby="findings-h">
      <div className="section-head">
        <h2 id="findings-h">Findings</h2>
        <span className="note">{count} recorded · every answer beside the page it cites</span>
      </div>
      {count === 0 ? (
        <div className="sheet"><Empty title="No findings emitted yet.">The specialists have not emitted a finding on this run. Each one will appear here with its confidence, verifier outcome and cited source.</Empty></div>
      ) : data.loadingResults && data.findings.length === 0 && data.unread.length === 0 ? (
        <Loading label="Loading results" />
      ) : (
        <FindingBoard rows={data.findings} unread={data.unread} stale={stale} verifier={verifier} />
      )}
    </section>
  );
}
