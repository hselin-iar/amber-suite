"use client";
/** One run, live: controls, replay, the call plan as a graph, findings, open items, panels. */
import { ListTree } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { BudgetBar } from "@/components/BudgetBar";
import { ControlBar, type PendingGate } from "@/components/ControlBar";
import { LinePlan } from "@/components/LinePlan";
import { LocateTimeline } from "@/components/LocateTimeline";
import { NeedsYouInbox } from "@/components/NeedsYouInbox";
import { Empty, Loading } from "@/components/Notices";
import { ReplayScrubber } from "@/components/ReplayScrubber";
import { StatusChip } from "@/components/StatusChip";
import { postControl } from "@/lib/api";
import { evidenceHref, runHref, traceHref } from "@/lib/links";
import { locatePlan } from "@/lib/plan-lines";
import { evidenceLink, useRunData, type FindingRow, type UnreadFinding } from "@/lib/run-data";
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
  const router = useRouter();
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
  const selectNode = (n: string) => router.replace(runHref(runId, n === selectedNode ? {} : { node: n }));

  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1 className="mono" style={{ fontSize: "var(--t-xl)" }}>{runId}</h1>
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
            <div className="section-head">
              <h2 id="graph-h">Call plan</h2>
              <span className="note">one line per node · stations are steps · select a line to follow it</span>
            </div>
            <LinePlan plan={plan} selected={selectedNode} onSelect={selectNode} />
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
              <FindingsSection rows={data.findings} unread={data.unread} stale={state.stale} loading={data.loadingResults} count={state.findings.length} />
              <section aria-labelledby="items-h" id="open-items">
                <div className="section-head"><h2 id="items-h">Open items</h2></div>
                <NeedsYouInbox
                  items={data.inbox}
                  initialOpen={params.get("item")}
                  onAnswer={async (item, answer) => {
                    const res = await postControl({
                      command: "answer_open_item",
                      run_id: item.run_id,
                      args: { open_item_id: item.open_item_id, answer },
                    });
                    resumeRun(item.run_id);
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
                    <div className="section-head"><h2>{panel.title}</h2><span className="note mono">{env.result_id}</span></div>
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

function FindingsSection({ rows, unread, stale, loading, count }: {
  rows: FindingRow[]; unread: UnreadFinding[]; stale: string[]; loading: boolean; count: number;
}) {
  return (
    <section aria-labelledby="findings-h">
      <div className="section-head">
        <h2 id="findings-h">Findings</h2>
        <span className="note">{count} emitted · every value opens its cited region</span>
      </div>
      {count === 0 ? (
        <div className="sheet"><Empty title="No findings emitted yet." /></div>
      ) : loading && rows.length === 0 && unread.length === 0 ? (
        <Loading label="Loading results" />
      ) : (
        <div className="ledger-scroll">
          <table className="ledger findings">
            <thead>
              <tr><th className="station">Finding</th><th>Statement</th><th>Severity</th><th>Freshness</th><th>Evidence</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const isStale = stale.includes(r.finding.finding_id);
                return (
                  <tr key={r.finding.finding_id} data-testid={`finding-${r.finding.finding_id}`}>
                    <td className="station">{r.finding.finding_id}</td>
                    <td>
                      {r.finding.statement}
                      {(r.finding.values ?? []).map((v) => (
                        <div key={v.field} className="note">
                          <span className="mono">{v.field}</span>{" "}
                          {v.evidence_ids?.[0] && r.evidence.find((e) => e.evidence_id === v.evidence_ids?.[0]) ? (
                            <Link href={evidenceLink(r, r.evidence.find((e) => e.evidence_id === v.evidence_ids?.[0])!)}>{String(v.value)}</Link>
                          ) : (
                            String(v.value)
                          )}
                        </div>
                      ))}
                    </td>
                    <td><StatusChip status={r.finding.severity} /></td>
                    <td><StatusChip status={isStale ? "stale" : (r.finding.freshness ?? "fresh")} /></td>
                    <td className="closure">
                      {r.evidence.length === 0 ? (
                        <span className="note">no evidence</span>
                      ) : (
                        r.evidence.map((ev) => (
                          <Link key={ev.evidence_id} href={evidenceLink(r, ev)} className="mono" aria-label={`Open evidence ${ev.evidence_id}`}>
                            p{ev.locator?.page ?? "?"} · {ev.evidence_id.slice(0, 7)}…
                          </Link>
                        ))
                      )}
                    </td>
                  </tr>
                );
              })}
              {unread.map((u) => (
                <tr key={u.findingId} data-testid={`finding-${u.findingId}`}>
                  <td className="station">{u.findingId}</td>
                  <td colSpan={4} className="note">
                    Emitted, but its stored result <code>{u.resultId}</code> is not readable from the API ({u.reason}).
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
