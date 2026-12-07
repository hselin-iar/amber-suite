"use client";
/**
 * Ask Amber: the console's front door. The handler writes one request in their own words and
 * attaches documents the package already holds; the console's stand-in router (a keyword table,
 * `lib/ask-router.ts`) picks one route the API publishes and shows it before anything is sent;
 * the run then renders below as Amber's response, live from the coordinator's recorded events.
 * Earlier threads stay on this desk; runs the API recorded elsewhere can be opened the same way.
 */
import { FileText, History, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { Conversation, ConversationContent, ConversationScrollButton } from "@/components/ai-elements/conversation";
import { Message, MessageContent } from "@/components/ai-elements/message";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { Suggestion, Suggestions } from "@/components/ai-elements/suggestion";
import { Composer, routeTitle } from "@/components/ask/Composer";
import { EvidencePane, type EvidenceTarget } from "@/components/ask/EvidencePane";
import { ErrorNotice, Loading } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import { Button } from "@/components/ui/button";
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
    <Suspense fallback={<main className="mx-auto w-full max-w-3xl p-6"><Loading label="Loading" /></main>}>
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
  const [evidence, setEvidence] = useState<EvidenceTarget | null>(null);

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
  const routeNotes = (
    <>
      {noRoute && outcome && !outcome.ok && <RouteMiss reason={outcome.reason} unserved={outcome.unserved} routes={routes!} />}
      {outcome?.ok && !routeOverride && outcome.choice.unserved.length > 0 && (
        <p className="px-1 text-xs text-muted-foreground">Your words also mention {outcome.choice.unserved.join(", ").replace(/_/g, " ")}, which this API does not run.</p>
      )}
    </>
  );

  if (!thread && !recordedRun) {
    return (
      <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-8 px-4 pt-[12vh] pb-12">
        <div className="flex flex-col gap-2">
          <h1 className="text-2xl font-semibold tracking-tight">What should Amber look at?</h1>
          <p className="text-sm text-muted-foreground">
            Describe what you need for this package and attach the documents it should read. The specialists do the work below your
            request, and anything that needs your decision stops and asks.
          </p>
        </div>
        <div className="flex flex-col gap-3">
          {composer}
          {routeNotes}
        </div>
        <Home threads={threads} onPick={setText} onForget={remove} routes={routes} />
      </main>
    );
  }

  return (
    <main className="flex h-[calc(100svh-3rem)] min-h-0 flex-none overflow-hidden">
      <div className="flex min-w-0 flex-1 flex-col">
        <Conversation className="min-h-0 flex-1">
          <ConversationContent className="mx-auto w-full max-w-3xl gap-6 px-4 py-6">
            {thread ? (
              <ThreadView thread={thread} onContinue={() => void send({ recall: thread })} sending={sending} onOpenEvidence={setEvidence} />
            ) : (
              <RecordedView runId={recordedRun!} onOpenEvidence={setEvidence} />
            )}
          </ConversationContent>
          <ConversationScrollButton />
        </Conversation>
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-2 px-4 pb-4">
          {composer}
          {routeNotes}
        </div>
      </div>
      {evidence && <EvidencePane target={evidence} onClose={() => setEvidence(null)} />}
    </main>
  );
}

function RouteMiss({ reason, unserved, routes }: { reason: string; unserved: string[]; routes: ServedRoute[] }) {
  const can = routable(routes);
  return (
    <div className="route-miss rounded-lg border bg-card p-3 text-sm" role="status">
      <p>
        {reason === "not-served"
          ? <>Your words point at {unserved.join(", ").replace(/_/g, " ")}, which this API does not run.</>
          : <>Amber could not tell which specialists to use for that.</>}{" "}
        It can route these here; pick one in the route menu or use its words:
      </p>
      <ul className="mt-2 flex flex-col gap-1 text-muted-foreground">
        {can.map(({ intent, route }) => (
          <li key={intent.target}><span className="text-foreground">{intent.label}</span> · {routeTitle(route)}</li>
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

function AmberMark() {
  return (
    <span aria-hidden="true" className="grid size-6 shrink-0 place-items-center rounded-md bg-primary text-xs font-bold text-primary-foreground">A</span>
  );
}

function ThreadView({ thread, onContinue, sending, onOpenEvidence }: {
  thread: Thread; onContinue: () => void; sending: boolean; onOpenEvidence: (t: EvidenceTarget) => void;
}) {
  const addRun = useThreads((s) => s.addRun);
  const update = useThreads((s) => s.update);
  const remember = useEventStore((s) => s.remember);
  const inFlight = thread.state === "sending";
  const index = useRunIndexWatch(inFlight);
  const candidates = inFlight
    ? (index.data?.runs ?? []).map((r) => r.run_id).filter((id) => !thread.before.includes(id) && !thread.runIds.includes(id))
    : [];
  const onMatch = useMemo(() => (runId: string) => { addRun(thread.id, runId); remember(runId); }, [addRun, remember, thread.id]);
  return (
    <>
      {candidates.map((id) => <RunProbe key={id} runId={id} requestId={thread.requestId} onMatch={onMatch} />)}
      <Message from="user" role="article" aria-label="Your request">
        <MessageContent>
          <p className="whitespace-pre-wrap">{thread.prompt}</p>
        </MessageContent>
        <div className="ml-auto flex flex-wrap justify-end gap-1.5 text-xs text-muted-foreground">
          {thread.documentIds.map((d) => (
            <span key={d} className="inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5"><FileText className="size-3" aria-hidden="true" /><span className="font-mono">{d}</span></span>
          ))}
          <span className="py-0.5">{new Date(thread.createdAt).toLocaleString()}</span>
        </div>
      </Message>

      <Message from="assistant" role="article" aria-label="Amber's response" className="max-w-full">
        <div className="flex items-center gap-2 text-sm">
          <AmberMark />
          <span className="font-medium">Amber</span>
          <span className="text-xs text-muted-foreground">sent to {routeTitle({ kind: thread.path.startsWith("/suite/") ? "suite" : "tool", path: thread.path, specialist: thread.path.split("/")[1] ?? null, name: thread.routeName, summary: null })} · {thread.size}</span>
        </div>
        {thread.runIds.length === 0 && inFlight && (
          <Shimmer className="text-sm">Starting the specialists. Their work shows here as soon as it is recorded.</Shimmer>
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
            onOpenEvidence={onOpenEvidence}
          />
        ))}
        {thread.state === "failed" && thread.runIds.length > 0 && <ErrorNotice error={thread.error} />}
      </Message>
    </>
  );
}

function RecordedView({ runId, onOpenEvidence }: { runId: string; onOpenEvidence: (t: EvidenceTarget) => void }) {
  const [verdicts, setVerdicts] = useState<Record<string, "released" | "denied">>({});
  return (
    <>
      <Message from="user" role="article" aria-label="Request">
        <MessageContent>
          <p className="text-muted-foreground">This run was started outside this chat, so there is no request text. Its recorded work is shown as it happened.</p>
        </MessageContent>
      </Message>
      <Message from="assistant" role="article" aria-label="Amber's response" className="max-w-full">
        <div className="flex items-center gap-2 text-sm"><AmberMark /><span className="font-medium">Amber</span><span className="text-xs text-muted-foreground">recorded run</span></div>
        <RunTurn runId={runId} resultIds={[]} verdicts={verdicts} onVerdict={(h, v) => setVerdicts((x) => ({ ...x, [h]: v }))} onOpenEvidence={onOpenEvidence} />
      </Message>
    </>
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
  const others = (index.data?.runs ?? []).map((r) => r.run_id).filter((id) => !mine.has(id)).reverse().slice(0, 6);
  const recent = [...threads].sort((a, b) => b.createdAt.localeCompare(a.createdAt)).slice(0, 5);
  return (
    <div className="flex flex-col gap-8">
      <section aria-label="Suggested requests" className="flex flex-col gap-2">
        <Suggestions className="w-full flex-wrap">
          {SUGGESTIONS.map((s) => {
            const o = routes ? routePrompt(s, routes) : null;
            return (
              <Suggestion
                key={s}
                suggestion={s}
                disabled={o !== null && !o.ok}
                title={o === null ? undefined : o.ok ? `${routeTitle(o.choice.route)} · ${o.choice.size}` : "Not available on this API"}
                onClick={(v) => { onPick(v); document.getElementById("ask-input")?.focus(); }}
                className="h-auto max-w-full py-1.5 font-normal whitespace-normal text-left"
              />
            );
          })}
        </Suggestions>
      </section>

      {recent.length > 0 && (
        <section aria-labelledby="threads-h" className="flex flex-col gap-2">
          <h2 id="threads-h" className="text-sm font-medium text-muted-foreground">Recent</h2>
          <ul className="history flex flex-col divide-y rounded-lg border">
            {recent.map((t) => {
              const last = t.runIds[t.runIds.length - 1];
              const st = last ? stateOf.get(last) : undefined;
              return (
                <li key={t.id} className="flex items-center gap-3 px-3 py-2.5">
                  <Link href={`/?t=${t.id}`} className="min-w-0 flex-1">
                    <span className="block truncate text-sm">{t.prompt}</span>
                    <span className="block truncate text-xs text-muted-foreground">
                      {routeTitle({ kind: t.path.startsWith("/suite/") ? "suite" : "tool", path: t.path, specialist: t.path.split("/")[1] ?? null, name: t.routeName, summary: null })} · {new Date(t.createdAt).toLocaleString()}
                    </span>
                  </Link>
                  {st ? <StatusChip status={st.paused ? "paused" : st.status} /> : <StatusChip status={t.state === "failed" ? "error" : "pending"} label={t.state === "failed" ? "failed" : t.state} />}
                  <Button variant="ghost" size="icon" className="size-7" onClick={() => onForget(t.id)} aria-label={`Remove "${t.prompt.slice(0, 40)}" from this desk`}>
                    <Trash2 className="size-4" aria-hidden="true" />
                  </Button>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {others.length > 0 && (
        <section aria-labelledby="recorded-h" className="flex flex-col gap-2">
          <h2 id="recorded-h" className="flex items-center gap-1.5 text-sm font-medium text-muted-foreground"><History className="size-4" aria-hidden="true" /> Runs recorded on this server</h2>
          <ul className="history history-runs flex flex-wrap gap-2">
            {others.map((id) => (
              <li key={id}><Link href={`/?run=${encodeURIComponent(id)}`} className="inline-flex rounded-md border px-2 py-1 font-mono text-xs text-muted-foreground hover:bg-accent hover:text-foreground">{id}</Link></li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
