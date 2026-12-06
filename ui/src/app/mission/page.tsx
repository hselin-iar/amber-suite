"use client";
/**
 * Mission control: one screen that answers what needs me, what is running, what changed and
 * whether anything is unsafe or stale. Every value is read from the folded run states and the
 * events the coordinator recorded; the console computes nothing.
 */
import { CirclePause, FolderOpen, Play, X } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { ErrorNotice, Loading } from "@/components/Notices";
import { PipelineStrip, SitRep, SpecialistMark, type SitCell } from "@/components/Intel";
import { StatusChip } from "@/components/StatusChip";
import { describe } from "@/components/TraceTimeline";
import { ApiError, postControl, RouteNotServed, useHealth, useProfile, useRunIndex, useServerRunStates } from "@/lib/api";
import { startDemoRun, type DemoSize } from "@/lib/demo";
import { runHref, traceHref } from "@/lib/links";
import type { RunState } from "@/lib/reducer";
import { SPECIALIST_IDS, toolShort } from "@/lib/specialists";
import { useEventStore, useRunStreams } from "@/lib/sse";

const TERMINAL = new Set(["complete", "partial", "abstained", "needs_human", "blocked", "error"]);
const STREAMED = 10;
const FEED_KINDS = new Set([
  "finding.emitted", "finding.stale", "open_item.created", "open_item.answered", "gate.fired",
  "handoff.requested", "handoff.released", "handoff.denied", "run.finished", "control.applied",
]);

export default function MissionControlPage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading" /></main>}>
      <MissionControl />
    </Suspense>
  );
}

function MissionControl() {
  const router = useRouter();
  const recent = useEventStore((s) => s.recent);
  const remember = useEventStore((s) => s.remember);
  const forget = useEventStore((s) => s.forget);
  const index = useRunIndex();
  const indexKey = (index.data?.runs ?? []).map((r) => r.run_id).join("|");
  const ids = useMemo(() => [...new Set([...recent, ...(indexKey ? indexKey.split("|") : [])])].slice(0, 30), [recent, indexKey]);
  const states = useServerRunStates(ids);
  const streams = useRunStreams(ids.slice(0, STREAMED));
  const profile = useProfile();
  const health = useHealth();
  const [runId, setRunId] = useState("");
  const [pausing, setPausing] = useState(false);
  const [starting, setStarting] = useState<DemoSize | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  // the command palette sends a failed "start demo run" here
  const failedStart = useSearchParams().get("start") === "failed"
    ? "The demo run could not be started: this API does not serve bid_leveling.level_bids (the demo coordinator does). Open a run by its id instead."
    : null;

  const rows = ids.map((id, i) => ({ id, q: states[i], onDesk: recent.includes(id) }));
  const loaded = rows.filter((r) => r.q?.data) as { id: string; q: { data: RunState }; onDesk: boolean }[];
  const running = loaded.filter((r) => !TERMINAL.has(r.q.data.status) && !r.q.data.paused);
  const openItems = loaded.flatMap((r) =>
    Object.entries(r.q.data.open_items).filter(([, o]) => o.state === "open").map(([oid, o]) => ({ run: r.id, id: oid, ...o })),
  );
  const blocking = openItems.filter((o) => o.blocking).length;
  const gates = loaded.flatMap((r) => Object.values(r.q.data.handoffs));
  const gatesWaiting = gates.filter((h) => h.state === "requested").length;
  const findings = loaded.reduce((n, r) => n + r.q.data.findings.length, 0);
  const stale = loaded.reduce((n, r) => n + r.q.data.stale.length, 0);
  const egress = ids.flatMap((id) => (streams[id]?.events ?? []).filter((e) => e.kind === "egress.decision"));
  const denials = egress.filter((e) => String((e.payload as Record<string, unknown>).decision) !== "allow");
  const feed = ids
    .flatMap((id) => (streams[id]?.events ?? []).filter((e) => FEED_KINDS.has(e.kind)))
    .sort((a, b) => b.ts.localeCompare(a.ts) || b.seq - a.seq)
    .slice(0, 6);

  const toolsSeen = new Map<string, Set<string>>();
  for (const r of loaded) for (const n of Object.values(r.q.data.nodes)) {
    if (!n.specialist) continue;
    const set = toolsSeen.get(n.specialist) ?? new Set<string>();
    if (n.tool) set.add(toolShort(n.tool));
    toolsSeen.set(n.specialist, set);
  }
  const served = new Set(health.data?.specialists ?? []);

  // attention first: blocking items, then live work, then the rest in desk order
  const rank = (r: (typeof loaded)[number]) =>
    Object.values(r.q.data.open_items).some((o) => o.state === "open" && o.blocking) ? 0 : !TERMINAL.has(r.q.data.status) ? 1 : Object.values(r.q.data.open_items).some((o) => o.state === "open") ? 2 : 3;
  const board = [...rows].sort((a, b) => (a.q?.data && b.q?.data ? rank(a as never) - rank(b as never) : 0));

  const pauseAll = async () => {
    setPausing(true);
    try {
      await Promise.all(running.map((r) => postControl({ command: "pause_run", run_id: r.id })));
    } finally {
      setPausing(false);
    }
  };
  const start = async (size: DemoSize) => {
    setStarting(size);
    setStartError(null);
    try {
      const { runId: id } = await startDemoRun(size);
      remember(id);
      router.push(runHref(id));
    } catch (err) {
      setStartError(
        err instanceof RouteNotServed
          ? "This API does not serve bid_leveling.level_bids (the demo coordinator does). Open a run by its id instead."
          : err instanceof ApiError || err instanceof Error ? err.message : String(err),
      );
    } finally {
      setStarting(null);
    }
  };

  const none = loaded.length === 0;
  const waiting = none && rows.some((r) => r.q?.isLoading);
  const quiet = (word: string) => ({ status: "pending" as const, statusLabel: waiting ? "loading" : word });
  const cells: SitCell[] = [
    {
      id: "needs-you", label: "Needs you", value: openItems.length, unit: openItems.length === 1 ? "open item" : "open items",
      ...(none ? quiet("no runs yet") : {
        status: blocking > 0 ? "blocking" : openItems.length > 0 ? "open" : "ok",
        statusLabel: blocking > 0 ? `${blocking} blocking` : openItems.length > 0 ? "none blocking" : "nothing waiting",
      }),
      sub: openItems.length > 0 ? "Answer to unblock the specialists" : "Specialists are not waiting on a person",
      href: "/needs-you",
    },
    {
      id: "running", label: "Running", value: running.length, unit: `of ${loaded.length} run${loaded.length === 1 ? "" : "s"}`,
      status: running.length > 0 ? "running" : "pending", statusLabel: running.length > 0 ? "live" : waiting ? "loading" : "idle",
      sub: `${loaded.filter((r) => r.q.data.paused).length} paused · ${loaded.filter((r) => TERMINAL.has(r.q.data.status)).length} finished`,
    },
    {
      id: "gates", label: "Handoff gates", value: gatesWaiting, unit: "waiting",
      ...(none ? quiet("no runs yet") : { status: gatesWaiting > 0 ? "requested" : "ok", statusLabel: gatesWaiting > 0 ? "your release" : "none waiting" }),
      sub: `${gates.filter((h) => h.state === "released").length} released · ${gates.filter((h) => h.state === "denied").length} denied`,
    },
    {
      id: "findings", label: "Findings", value: findings, unit: "recorded",
      ...(none ? quiet("no runs yet") : { status: stale > 0 ? "stale" : "fresh", statusLabel: stale > 0 ? `${stale} stale` : "none stale" }),
      sub: "Each cites its source page",
    },
    {
      id: "safety", label: "Egress", value: profile.data?.kind ?? "…", unit: profile.data ? "profile" : undefined,
      ...(denials.length > 0 ? { status: "denied", statusLabel: `${denials.length} denied` }
        : egress.length > 0 ? { status: "ok", statusLabel: "no denial recorded" } : quiet("no gated call recorded")),
      sub: `${egress.length} gated call${egress.length === 1 ? "" : "s"} recorded on the runs in view`,
      href: "/deployment",
    },
  ];

  return (
    <main className="page">
      <header className="page-head">
        <div>
          <h1>Mission control</h1>
          <p className="sub">What needs you, what is running, what changed and what is unsafe, as the coordinator recorded it.</p>
        </div>
        <div className="tools">
          <form
            className="tools"
            onSubmit={(e) => {
              e.preventDefault();
              if (runId) router.push(runHref(runId));
              else document.getElementById("open-run")?.focus();
            }}
          >
            <label className="sr-only" htmlFor="open-run">Run id</label>
            <input id="open-run" className="input mono" placeholder="RUN-…" value={runId}
              onChange={(e) => setRunId(e.target.value.trim())} style={{ width: "22ch" }} />
            <button type="submit" className="btn">
              <FolderOpen size={15} aria-hidden="true" /> Open run
            </button>
          </form>
          <button type="button" className="btn" onClick={() => void pauseAll()} disabled={running.length === 0 || pausing}
            aria-busy={pausing} title="pause_run on every running run in view">
            <CirclePause size={15} aria-hidden="true" /> Pause all ({running.length})
          </button>
        </div>
      </header>

      {health.error && !(health.error instanceof RouteNotServed) && <ErrorNotice error={health.error} />}
      {index.error && !(index.error instanceof RouteNotServed) && <ErrorNotice error={index.error} />}

      <SitRep label="Situation" cells={cells} />

      {ids.length === 0 ? (
        <div className="split">
          <section className="start" aria-labelledby="start-h">
            <div>
              <h2 id="start-h">Start with a run</h2>
              <p className="lede">
                A run is one package going through the specialists. The console shows every step as the coordinator records it,
                and nothing the backend did not emit.
              </p>
              <div className="start-actions">
                <button type="button" className="btn" data-variant="primary" onClick={() => void start("medium")} disabled={starting !== null} aria-busy={starting === "medium"}>
                  <Play size={15} aria-hidden="true" /> Start demo run
                </button>
                <button type="button" className="btn" onClick={() => void start("large")} disabled={starting !== null} aria-busy={starting === "large"}
                  title="Large: each handoff waits behind the operator gate, so the run ends needing you">
                  <Play size={15} aria-hidden="true" /> Start large run (stops at a gate)
                </button>
              </div>
              {(startError ?? failedStart) && <p className="note" role="alert" style={{ paddingLeft: "var(--s-5)", marginTop: "var(--s-3)" }}>{startError ?? failedStart}</p>}
              <p className="note" style={{ paddingLeft: "var(--s-5)", marginTop: "var(--s-3)" }}>
                Both call <code>bid_leveling.level_bids</code> on the demo coordinator with its golden request. Or press <kbd className="mono">⌘K</kbd> and paste a run id.
              </p>
            </div>
            <ol className="start-steps" aria-label="Demo path">
              <li><div><strong>Watch the plan run</strong><span>Painted lines per specialist, steps and handoffs on one time scale.</span></div></li>
              <li><div><strong>Scrub the replay</strong><span>Drag back to any recorded event and see the state as it was.</span></div></li>
              <li><div><strong>Open a finding&apos;s source</strong><span>Every value links to the cited page and region.</span></div></li>
              <li><div><strong>Answer what needs you</strong><span>Open items and handoff gates; each answer is an audited decision.</span></div></li>
              <li><div><strong>Check egress and audit</strong><span>Which calls were gated, which were denied, what ran where.</span></div></li>
            </ol>
          </section>
          <aside className="stack"><Roster served={served} toolsSeen={toolsSeen} healthLoaded={Boolean(health.data)} /></aside>
        </div>
      ) : (
        <div className="split">
          <section aria-labelledby="runs-h" className="stack">
            <div className="section-head">
              <h2 id="runs-h">Runs</h2>
              <span className="note">
                {ids.length} in view · {index.data ? "listed by the API" : "opened on this desk"} · attention first, refreshed every 5 s
              </span>
            </div>
            <ul className="board">
              {board.map(({ id, q, onDesk }) => (
                <RunRow key={id} id={id} state={q?.data} loading={q?.isLoading ?? true}
                  error={q?.error ? (q.error as Error).message : null} onForget={onDesk ? () => forget(id) : undefined} />
              ))}
            </ul>
            {index.error instanceof RouteNotServed && (
              <p className="note">The API serves no run index, so this list is the runs opened on this desk. Open a run by id to add it.</p>
            )}
          </section>

          <aside className="stack">
            <section className="side-card" aria-label="Needs you">
              <h3>Needs you {openItems.length > 0 && <span className="count-pill">{openItems.length}</span>}</h3>
              {openItems.length === 0 ? (
                <p className="note">Nothing open on the runs in view.</p>
              ) : (
                <>
                  <ul className="queue">
                    {[...openItems].sort((a, b) => Number(b.blocking) - Number(a.blocking)).slice(0, 6).map((o) => (
                      <li key={o.id}>
                        <Link href={`${runHref(o.run)}?item=${encodeURIComponent(o.id)}#open-items`}>
                          <span className="queue-reason">{o.reason_code.replace(/_/g, " ").toLowerCase()}</span>
                          <span className="queue-meta">
                            {o.blocking ? <StatusChip status="blocking" /> : <StatusChip status="open" />}
                            <span>{o.owner_role.replace(/_/g, " ")}</span>
                            <span className="mono">{o.run.slice(-8)}</span>
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                  <Link href="/needs-you" className="btn" data-variant="primary">
                    Answer {openItems.length} item{openItems.length === 1 ? "" : "s"}
                  </Link>
                </>
              )}
            </section>
            <Roster served={served} toolsSeen={toolsSeen} healthLoaded={Boolean(health.data)} />
            <section className="side-card" aria-label="Recorded last">
              <h3>Recorded last</h3>
              {feed.length === 0 ? (
                <p className="note">No finding, item, gate or finish recorded on the runs streamed here yet.</p>
              ) : (
                <ul className="feed">
                  {feed.map((e) => (
                    <li key={`${e.run_id}:${e.seq}`}>
                      <time dateTime={e.ts}>{e.ts.slice(11, 19)}</time>
                      <Link href={traceHref(e.run_id, { step: e.seq })}>
                        <span className="feed-kind">{e.kind}</span> {describe(e)}
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section className="side-card" aria-label="API">
              <h3>API</h3>
              {health.data ? (
                <dl className="kv">
                  <dt>status</dt>
                  <dd><StatusChip status={health.data.status === "ok" ? "complete" : "error"} label={health.data.status} /></dd>
                  <dt>schema</dt>
                  <dd className="mono">{health.data.schema_version}</dd>
                </dl>
              ) : health.error ? (
                <p className="note">{(health.error as Error).message}</p>
              ) : (
                <div className="skeleton" />
              )}
            </section>
          </aside>
        </div>
      )}
    </main>
  );
}

function Roster({ served, toolsSeen, healthLoaded }: { served: Set<string>; toolsSeen: Map<string, Set<string>>; healthLoaded: boolean }) {
  const ids = [...new Set([...SPECIALIST_IDS, ...served])];
  return (
    <section className="side-card" aria-label="Specialists">
      <h3>Specialists</h3>
      <ul className="roster">
        {ids.map((id) => {
          const isServed = served.has(id);
          const tools = [...(toolsSeen.get(id) ?? [])];
          return (
            <li key={id} data-served={healthLoaded ? isServed : undefined}>
              <SpecialistMark id={id} />
              {healthLoaded && (isServed ? <StatusChip status="ok" label="served" /> : <span className="note">not served here</span>)}
              {tools.length > 0 && <span className="roster-tools">{tools.join(" · ")}</span>}
            </li>
          );
        })}
      </ul>
      <p className="note">Served = listed by this API&apos;s health route. Tool names are the ones recorded in runs.</p>
    </section>
  );
}

function RunRow({ id, state, loading, error, onForget }: {
  id: string; state: RunState | undefined; loading: boolean; error: string | null; onForget?: () => void;
}) {
  const open = Object.values(state?.open_items ?? {}).filter((o) => o.state === "open");
  const blocking = open.some((o) => o.blocking);
  const live = state ? !TERMINAL.has(state.status) && !state.paused : false;
  return (
    <li className="board-row" data-testid={`run-row-${id}`} data-attention={blocking} data-live={live}>
      <div className="board-main">
        <div className="board-head">
          <Link href={runHref(id)} className="board-id">{id}</Link>
          {state ? <StatusChip status={state.paused ? "paused" : state.status} /> : loading ? <div className="skeleton" style={{ width: 80 }} /> : <span className="note">{error}</span>}
          {state && (
            <span className="board-meta">
              {state.size ?? "size ?"} · {state.mode ?? "mode ?"} · {state.profile?.id ?? "profile ?"} · seq {state.last_seq}
            </span>
          )}
        </div>
        {state ? <PipelineStrip state={state} /> : <div className="skeleton" style={{ width: "50%" }} />}
      </div>
      {state && (
        <div className="board-side">
          <Link href={traceHref(id, { kind: "step" })}>{state.counts.steps}<small>steps</small></Link>
          <Link href={traceHref(id, { kind: "tool" })}>{state.counts.tool_calls}<small>tool calls</small></Link>
          <Link href={traceHref(id, { kind: "llm" })}>{state.counts.tokens_in + state.counts.tokens_out}<small>tokens</small></Link>
        </div>
      )}
      <div className="board-tools">
        {open.length > 0 && (
          <Link href={`${runHref(id)}#open-items`} aria-label={`${open.length} open items on ${id}`}>
            <StatusChip status={blocking ? "blocking" : "open"} label={`${open.length} open item${open.length === 1 ? "" : "s"}${blocking ? ", blocking" : ""}`} />
          </Link>
        )}
        {Object.values(state?.handoffs ?? {}).filter((h) => h.state === "requested").length > 0 && (
          <Link href={runHref(id)}><StatusChip status="requested" label="handoff gate waiting" /></Link>
        )}
        {state && state.stale.length > 0 && <StatusChip status="stale" label={`${state.stale.length} stale`} />}
        {onForget && (
          <button type="button" className="trace-toggle board-forget" onClick={onForget} aria-label={`Remove ${id} from this desk`}>
            <X size={14} aria-hidden="true" />
          </button>
        )}
      </div>
    </li>
  );
}
