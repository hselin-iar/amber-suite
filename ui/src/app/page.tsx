"use client";
/**
 * Ask Amber: the console's front door. The handler writes one request in their own words and
 * attaches documents the package already holds; the console's stand-in router (a keyword table,
 * `lib/ask-router.ts`) picks one route the API publishes and shows it before anything is sent;
 * the run then renders below as Amber's response, live from the coordinator's recorded events.
 * Earlier threads stay on this desk; runs the API recorded elsewhere can be opened the same way.
 */
import { CornerDownRight, MessageSquareText, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { Composer, routeTitle } from "@/components/ask/Composer";
import { ErrorNotice, Loading } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import {
  ApiError,
  getJson,
  postRun,
  RouteNotServed,
  useDocuments,
  useProfile,
  useRunIndex,
  useRunIndexWatch,
  useServedRoutes,
  useServerRunStates,
} from "@/lib/api";
import { routable, routePrompt, sizeOf, type Size } from "@/lib/ask-router";
import type { ServedRoute } from "@/lib/served-routes";
import { useEventStore, useRunStream } from "@/lib/sse";
import { askBody, newId, useThreads, type Thread } from "@/lib/threads";
import { RunTurn } from "./_ask/RunTurn";

export default function AskPage() {
  return (
    <Suspense fallback={<main className="page"><Loading label="Loading" /></main>}>
      <Ask />
    </Suspense>
  );
}

/** Prompts that show what the stand-in can route on the demo API; each is routed live, not assumed. */
const SUGGESTIONS = [
  "Level the bids on this package and flag anything that needs a person",
  "Run a full award-readiness assessment of the package",
  "Quick lead time check on the generator",
  "What is the delivery risk against the need-by dates?",
];

function Ask() {
  const params = useSearchParams();
  const router = useRouter();
  const threadId = params.get("t");
  const recordedRun = params.get("run");
  const threads = useThreads((s) => s.threads);
  const add = useThreads((s) => s.add);
  const update = useThreads((s) => s.update);
  const addRun = useThreads((s) => s.addRun);
  const remove = useThreads((s) => s.remove);
  const remember = useEventStore((s) => s.remember);
  const thread = threads.find((t) => t.id === threadId) ?? null;

  const served = useServedRoutes();
  const docs = useDocuments();
  const profile = useProfile();
  const routes = served.data?.routes ?? null;
  const [text, setText] = useState("");
  const [attached, setAttached] = useState<string[]>([]);
  const [routeOverride, setRouteOverride] = useState<string | null>(null);
  const [sizeOverride, setSizeOverride] = useState<Size | null>(null);
  const [sending, setSending] = useState(false);

  const outcome = useMemo(() => (routes && text.trim() ? routePrompt(text, routes) : null), [routes, text]);
  const route = routeOverride ? (routes?.find((r) => r.path === routeOverride) ?? null) : outcome?.ok ? outcome.choice.route : null;
  const size: Size = sizeOverride ?? (outcome?.ok ? outcome.choice.size : sizeOf(text));
  const documents = docs.data?.documents ?? null;
  const documentsNote = docs.error instanceof RouteNotServed
    ? "This API serves no document list, so nothing can be attached; the request names no documents."
    : docs.error ? (docs.error as Error).message : null;
  const routesNote = served.error ? `route table not read: ${(served.error as Error).message}` : !routes ? "reading the API's routes…" : routes.length === 0 ? "this API publishes no run route" : null;

  const blocked = !text.trim() ? "Write a request first."
    : !route ? "Pick a route: the stand-in found none for these words."
    : documents && attached.length === 0 ? "Attach at least one document from this package."
    : !profile.data ? "Waiting for the active profile." : null;
  const noRoute = text.trim() && routes && !route;

  const send = async (opts?: { recall?: Thread }) => {
    const recall = opts?.recall;
    if (!recall && (!route || blocked)) return;
    const index = await getJson<{ runs: { run_id: string }[] }>("/runs").catch(() => ({ runs: [] }));
    const before = index.runs.map((r) => r.run_id);
    let t: Thread;
    if (recall) {
      t = recall;
      update(t.id, { state: "sending", before: [...before, ...t.runIds], error: null });
    } else {
      const requestId = newId("REQ");
      t = {
        id: newId("THR"),
        prompt: text.trim(),
        createdAt: new Date().toISOString(),
        path: route!.path,
        routeName: route!.name,
        size,
        documentIds: attached,
        body: askBody({ requestId, prompt: text, documentIds: attached, size, profileId: profile.data!.id }),
        requestId,
        before,
        runIds: [],
        resultIds: [],
        state: "sending",
        error: null,
        verdicts: {},
      };
      add(t);
      router.push(`/?t=${t.id}`);
      setText("");
      setRouteOverride(null);
      setSizeOverride(null);
    }
    setSending(true);
    try {
      const env = await postRun(t.path, t.body);
      addRun(t.id, env.run.run_id);
      remember(env.run.run_id);
      update(t.id, (cur) => ({ state: "answered", resultIds: cur.resultIds.includes(env.result_id) ? cur.resultIds : [...cur.resultIds, env.result_id] }));
    } catch (err) {
      const message = err instanceof RouteNotServed
        ? `This API does not serve POST /v1${t.path}.`
        : err instanceof ApiError ? `${err.code}: ${err.message}` : err instanceof Error ? err.message : String(err);
      update(t.id, { state: "failed", error: message });
    } finally {
      setSending(false);
    }
  };

  const composer = (
    <Composer
      value={text}
      onChange={setText}
      documents={documents}
      documentsNote={documentsNote}
      attached={attached}
      onToggleDocument={(id) => setAttached((a) => (a.includes(id) ? a.filter((x) => x !== id) : [...a, id]))}
      routes={routes}
      routesNote={routesNote}
      outcome={outcome}
      route={route}
      size={size}
      overridden={routeOverride !== null}
      onRoute={setRouteOverride}
      onSize={setSizeOverride}
      onSend={() => void send()}
      sending={sending}
      blocked={blocked}
      compact={Boolean(thread || recordedRun)}
    />
  );

  return (
    <main className="page ask-page">
      <header className="ask-head">
        <h1><MessageSquareText size={20} aria-hidden="true" /> Ask Amber</h1>
        {(thread || recordedRun) && (
          <Link href="/" className="btn btn-quiet"><Plus size={15} aria-hidden="true" /> New thread</Link>
        )}
      </header>

      {composer}
      {noRoute && outcome && !outcome.ok && <RouteMiss reason={outcome.reason} unserved={outcome.unserved} routes={routes!} />}
      {outcome?.ok && !routeOverride && outcome.choice.unserved.length > 0 && (
        <p className="note ask-aside">Your words also point at {outcome.choice.unserved.join(", ").replace(/_/g, " ")}, which this API does not serve.</p>
      )}

      {thread ? (
        <ThreadView thread={thread} onContinue={() => void send({ recall: thread })} sending={sending} />
      ) : recordedRun ? (
        <RecordedView runId={recordedRun} />
      ) : (
        <Home threads={threads} onPick={setText} onForget={remove} routes={routes} />
      )}
    </main>
  );
}

function RouteMiss({ reason, unserved, routes }: { reason: string; unserved: string[]; routes: ServedRoute[] }) {
  const can = routable(routes);
  return (
    <div className="route-miss" role="status">
      <p>
        {reason === "not-served"
          ? <>Your words point at {unserved.join(", ").replace(/_/g, " ")}, which this API does not serve.</>
          : <>The stand-in router found no route for these words.</>}{" "}
        It can route these on this API; pick one in the route list or use its words:
      </p>
      <ul>
        {can.map(({ intent, route }) => (
          <li key={intent.target}><strong>{intent.label}</strong> <span className="mono">{route.name}</span></li>
        ))}
      </ul>
    </div>
  );
}

/** Attributes a run in the index to a thread whose request is still in flight (by request id). */
function RunProbe({ runId, requestId, onMatch }: { runId: string; requestId: string; onMatch: (runId: string) => void }) {
  const stream = useRunStream(runId);
  const first = stream.events[0];
  useEffect(() => {
    if (first && first.request_id === requestId) onMatch(runId);
  }, [first, requestId, runId, onMatch]);
  return null;
}

function ThreadView({ thread, onContinue, sending }: { thread: Thread; onContinue: () => void; sending: boolean }) {
  const addRun = useThreads((s) => s.addRun);
  const update = useThreads((s) => s.update);
  const remember = useEventStore((s) => s.remember);
  const inFlight = thread.state === "sending";
  const index = useRunIndexWatch(inFlight);
  const candidates = inFlight
    ? (index.data?.runs ?? []).map((r) => r.run_id).filter((id) => !thread.before.includes(id) && !thread.runIds.includes(id))
    : [];
  const onMatch = useMemo(() => (runId: string) => { addRun(thread.id, runId); remember(runId); }, [addRun, remember, thread.id]);
  const docTitles = thread.documentIds;
  return (
    <div className="thread">
      {candidates.map((id) => <RunProbe key={id} runId={id} requestId={thread.requestId} onMatch={onMatch} />)}
      <article className="msg-you" aria-label="Your request">
        <p className="msg-text">{thread.prompt}</p>
        <div className="msg-meta">
          {docTitles.map((d) => <span key={d} className="doc-chip doc-chip-static mono">{d}</span>)}
          <span>{new Date(thread.createdAt).toLocaleString()}</span>
          <span className="mono">{thread.requestId}</span>
        </div>
      </article>

      <article className="msg-amber" aria-label="Amber's response">
        <header className="amber-head">
          <span className="amber-mark" aria-hidden="true">A</span>
          <strong>Amber</strong>
          <span className="routed">
            <CornerDownRight size={13} aria-hidden="true" />
            routed by the console stand-in to <span className="mono">POST /v1{thread.path}</span> · {thread.size}
          </span>
        </header>
        {thread.runIds.length === 0 && inFlight && (
          <p className="waiting"><span className="live-dot" aria-hidden="true" /> Calling <span className="mono">{thread.routeName}</span>; the run appears here as soon as the coordinator records it.</p>
        )}
        {thread.state === "failed" && thread.runIds.length === 0 && <ErrorNotice error={thread.error} />}
        {thread.runIds.map((id, i) => (
          <RunTurn
            key={id}
            runId={id}
            resultIds={thread.resultIds}
            verdicts={thread.verdicts}
            onVerdict={(hid, v) => update(thread.id, (cur) => ({ verdicts: { ...cur.verdicts, [hid]: v } }))}
            onContinue={i === thread.runIds.length - 1 ? onContinue : undefined}
            continuing={sending || inFlight}
            requestId={thread.requestId}
            continued={i > 0}
          />
        ))}
        {thread.state === "failed" && thread.runIds.length > 0 && <ErrorNotice error={thread.error} />}
      </article>
    </div>
  );
}

function RecordedView({ runId }: { runId: string }) {
  const [verdicts, setVerdicts] = useState<Record<string, "released" | "denied">>({});
  return (
    <div className="thread">
      <article className="msg-you" data-recorded="true" aria-label="Request">
        <p className="msg-text note">No prompt on this desk: this run was started outside Ask Amber. Its recorded work is shown as it happened.</p>
      </article>
      <article className="msg-amber" aria-label="Amber's response">
        <header className="amber-head">
          <span className="amber-mark" aria-hidden="true">A</span>
          <strong>Amber</strong>
          <span className="routed">recorded run</span>
        </header>
        <RunTurn runId={runId} resultIds={[]} verdicts={verdicts} onVerdict={(h, v) => setVerdicts((x) => ({ ...x, [h]: v }))} />
      </article>
    </div>
  );
}

function Home({ threads, onPick, onForget, routes }: {
  threads: Thread[]; onPick: (s: string) => void; onForget: (id: string) => void; routes: ServedRoute[] | null;
}) {
  const lastRuns = threads.map((t) => t.runIds[t.runIds.length - 1] ?? "").filter(Boolean);
  const states = useServerRunStates(lastRuns);
  const stateOf = new Map(lastRuns.map((id, i) => [id, states[i]?.data]));
  const index = useRunIndex();
  const mine = new Set(threads.flatMap((t) => t.runIds));
  const others = (index.data?.runs ?? []).map((r) => r.run_id).filter((id) => !mine.has(id)).reverse().slice(0, 8);
  return (
    <div className="ask-home">
      <section aria-labelledby="try-h" className="ask-try">
        <h2 id="try-h">Try</h2>
        <ul>
          {SUGGESTIONS.map((s) => {
            const o = routes ? routePrompt(s, routes) : null;
            return (
              <li key={s}>
                <button type="button" onClick={() => { onPick(s); document.getElementById("ask-input")?.focus(); }}>
                  <span className="try-text">{s}</span>
                  <span className="try-route">{o === null ? "…" : o.ok ? <>{routeTitle(o.choice.route)} · {o.choice.size}</> : "not routable on this API"}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </section>

      <section aria-labelledby="threads-h" className="ask-history">
        <h2 id="threads-h">Threads</h2>
        {threads.length === 0 ? (
          <p className="note">No threads on this desk yet. Each request you send starts one; it keeps the prompt, the route and the runs it started.</p>
        ) : (
          <ul className="history">
            {threads.map((t) => {
              const last = t.runIds[t.runIds.length - 1];
              const st = last ? stateOf.get(last) : undefined;
              return (
                <li key={t.id}>
                  <Link href={`/?t=${t.id}`} className="history-link">
                    <span className="history-prompt">{t.prompt}</span>
                    <span className="history-meta">
                      <span className="mono">{t.routeName}</span> · {t.size} · {t.runIds.length} run{t.runIds.length === 1 ? "" : "s"} · {new Date(t.createdAt).toLocaleString()}
                    </span>
                  </Link>
                  {st ? <StatusChip status={st.paused ? "paused" : st.status} /> : <StatusChip status={t.state === "failed" ? "error" : "pending"} label={t.state === "failed" ? "failed" : t.state} />}
                  <button type="button" className="trace-toggle" onClick={() => onForget(t.id)} aria-label={`Remove thread "${t.prompt.slice(0, 40)}" from this desk`}>
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        {others.length > 0 && (
          <>
            <h3 className="ask-sub">Recorded on this API</h3>
            <ul className="history history-runs">
              {others.map((id) => (
                <li key={id}><Link href={`/?run=${encodeURIComponent(id)}`} className="mono">{id}</Link></li>
              ))}
            </ul>
          </>
        )}
      </section>
    </div>
  );
}
