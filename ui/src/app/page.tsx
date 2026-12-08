"use client";
/**
 * Ask Amber: the console's front door. The handler writes one request in their own words and
 * attaches documents the package already holds; the console's stand-in router (a keyword table,
 * `lib/ask-router.ts`) picks one route the API publishes and shows it before anything is sent;
 * the run then renders below as Amber's response, live from the coordinator's recorded events.
 * A follow-up is a new turn of the same conversation. Earlier conversations stay on this desk; runs the API recorded elsewhere can be opened the same way.
 */
import { useQueryClient } from "@tanstack/react-query";
import { ChevronRight, FileText, History, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import type { Envelope } from "@/contract";
import { Conversation, ConversationContent, ConversationScrollButton } from "@/components/ai-elements/conversation";
import { Message, MessageContent } from "@/components/ai-elements/message";
import { Suggestion, Suggestions } from "@/components/ai-elements/suggestion";
import { AgentActivity } from "@/components/ask/AgentActivity";
import { Composer, routeTitle } from "@/components/ask/Composer";
import { EvidencePane, type EvidenceTarget } from "@/components/ask/EvidencePane";
import { buildReport } from "@/lib/report-download";
import { MarkdownMessage } from "@/components/ask/MarkdownMessage";
import { ErrorNotice, Loading } from "@/components/Notices";
import { StatusChip } from "@/components/StatusChip";
import { Button } from "@/components/ui/button";
import {
  ApiError,
  getJson,
  postControl,
  postRun,
  RouteNotServed,
  startRunAsync,
  streamChat,
  uploadDocument,
  useDocuments,
  useProfile,
  useRunIndex,
  useRunIndexWatch,
  useServedRoutes,
  useServerRunStates,
  type PackageDocument,
} from "@/lib/api";
import { routable, routePrompt, sizeOf, type Size } from "@/lib/ask-router";
import type { ServedRoute } from "@/lib/served-routes";
import { resumeRun, useEventStore, useRunStream, useRunStreams } from "@/lib/sse";
import { applyToolEvent, askBody, chatOf, chatsOf, endChat, newId, useThreads, type Thread } from "@/lib/threads";
import { AgentRun } from "./_ask/AgentRun";
import { RunTurn } from "./_ask/RunTurn";
import { TurnAsks } from "./_ask/TurnAsks";

/** The chat streams in flight, by turn id; kept outside the page so leaving it loses no stop. */
const streaming = new Map<string, AbortController>();

export default function AskPage() {
  return (
    <Suspense fallback={<main className="mx-auto w-full max-w-3xl p-6"><Loading label="Loading" /></main>}>
      <Ask />
    </Suspense>
  );
}

/** Starters: a short label, and the request it puts in the box. Each is routed live, not assumed. */
const SUGGESTIONS = [
  { label: "Level the bids", prompt: "Level the bids on this package and flag anything that needs a person" },
  { label: "Award readiness", prompt: "Run a full award-readiness assessment of the package" },
  { label: "Lead time", prompt: "Quick lead time check on this equipment" },
  { label: "Delivery risk", prompt: "What is the delivery risk against the need-by dates?" },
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
  const removeChat = useThreads((s) => s.removeChat);
  const remember = useEventStore((s) => s.remember);
  const forget = useEventStore((s) => s.forget);
  // `?t=` names a conversation; a link to one of its turns opens the same conversation
  const named = threads.find((t) => t.id === threadId || chatOf(t) === threadId);
  const chatId = named ? chatOf(named) : null;
  const turns = useMemo(
    () => (chatId ? threads.filter((t) => chatOf(t) === chatId).sort((a, b) => a.createdAt.localeCompare(b.createdAt)) : []),
    [threads, chatId],
  );
  const latest = turns[turns.length - 1] ?? null;
  const running = latest?.chatMode && latest.state === "sending" ? latest : null;

  const served = useServedRoutes();
  const docs = useDocuments();
  const profile = useProfile();
  const qc = useQueryClient();
  const routes = served.data?.routes ?? null;
  const [text, setText] = useState("");
  const [attached, setAttached] = useState<string[]>([]);
  const [routeOverride, setRouteOverride] = useState<string | null>(null);
  const [sizeOverride, setSizeOverride] = useState<Size | null>(null);
  const [sending, setSending] = useState(false);
  const [uploads, setUploads] = useState(0);
  const uploading = uploads > 0;
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<EvidenceTarget | null>(null);
  const answers = useThreads((s) => s.answers);
  const takeAnswers = useThreads((s) => s.takeAnswers);

  const liveChat = Boolean(routes && routes.length > 0);
  const outcome = useMemo(() => (routes && text.trim() ? routePrompt(text, routes) : null), [routes, text]);
  const route = routeOverride ? (routes?.find((r) => r.path === routeOverride) ?? null) : outcome?.ok ? outcome.choice.route : null;
  const size: Size = sizeOverride ?? (outcome?.ok ? outcome.choice.size : sizeOf(text));
  // a chosen agent goes to the orchestrator, limited to that agent; a chosen plan is called directly
  const agent = routeOverride && route?.kind === "tool" ? route.specialist : null;
  const plan = routeOverride && route?.kind === "suite";
  const documents = docs.data?.documents ?? null;
  const documentsNote = docs.error instanceof RouteNotServed
    ? "This API serves no document list, so nothing can be attached; the request names no documents."
    : docs.error ? (docs.error as Error).message : null;
  const routesNote = served.error ? `route table not read: ${(served.error as Error).message}` : !routes ? "reading the API's routes…" : routes.length === 0 ? "this API publishes no run route" : null;

  const blocked = uploading ? "Waiting for the upload to finish."
    : !text.trim() ? "Write a request first."
    : !liveChat && !route ? "Pick a route: the stand-in found none for these words."
    : plan && documents && attached.length === 0 ? "Attach at least one document from this package."
    : !profile.data ? "Waiting for the active profile." : null;
  const noRoute = !liveChat && text.trim() && routes && !route;

  const handleUploadFiles = async (files: FileList | File[]) => {
    const batch = Array.from(files);
    setUploads((n) => n + 1);
    setUploadError(null);
    const failures: string[] = [];
    try {
      for (const f of batch) {
        try {
          const rec = await uploadDocument(f);
          setAttached((a) => (a.includes(rec.document_id) ? a : [...a, rec.document_id]));
        } catch (err) {
          failures.push(`${f.name}: ${err instanceof Error ? err.message : String(err)}`);
        }
      }
      await qc.invalidateQueries({ queryKey: ["documents"] });
    } finally {
      if (failures.length > 0) setUploadError(failures.join(" · "));
      setUploads((n) => n - 1);
    }
  };

  /** Ends the turn being answered and puts its request back in the box. */
  const stop = (turn: Thread) => {
    streaming.get(turn.id)?.abort();
    streaming.delete(turn.id);
    remove(turn.id);
    turn.runIds.forEach(forget); // a stopped run asks nothing of the handler
    setText(turn.prompt);
    setAttached(turn.documentIds);
    setSending(false);
    if (turns.length <= 1) router.push("/");
    document.getElementById("ask-input")?.focus();
  };

  const send = async (opts?: { recall?: Thread; answer?: { text: string; documentIds: string[]; specialist?: string | null } }) => {
    const recall = opts?.recall;
    // an answer goes on by itself: what is in the composer is neither sent nor cleared
    const answer = opts?.answer;
    if (!recall && !answer && (blocked || uploading)) return;
    if (!recall && !liveChat && !route) return;
    const prompt = answer?.text ?? text.trim();
    const files = answer?.documentIds ?? attached;
    const index = await getJson<{ runs: { run_id: string }[] }>("/runs").catch(() => ({ runs: [] }));
    const before = index.runs.map((r) => r.run_id);
    const useChatStream = !recall && (Boolean(answer) || !plan) && liveChat;
    // what the conversation above already holds
    const prior = turns;
    const held = [...new Set(prior.flatMap((x) => x.contextDocumentIds ?? x.documentIds))];
    const reviewed = [...new Set(prior
      .filter((x) => x.state === "answered" || x.state === "incomplete")
      .flatMap((x) => x.contextDocumentIds ?? x.documentIds))];
    let t: Thread;
    if (recall) {
      t = recall;
      update(t.id, { state: "sending", before: [...before, ...t.runIds], error: null });
    } else {
      const requestId = newId("REQ");
      const targetRoute = route ?? routes![0]!;
      const id = newId("THR");
      const added = files.filter((d) => !held.includes(d));
      t = {
        id,
        chatId: chatId ?? id,
        contextDocumentIds: [...held, ...added],
        statusLog: [],
        runSpecialists: {},
        runParents: {},
        sections: [],
        prompt,
        createdAt: new Date().toISOString(),
        path: useChatStream ? "/chat" : targetRoute.path,
        routeName: useChatStream ? "amber.chat" : targetRoute.name,
        size: answer ? latest!.size : size,
        documentIds: useChatStream ? added : files,
        body: askBody({ requestId, prompt, documentIds: files, size, profileId: profile.data!.id }),
        requestId,
        before,
        runIds: [],
        resultIds: [],
        state: "sending",
        error: null,
        verdicts: {},
        chatMode: useChatStream,
        statusText: useChatStream ? "Starting full orchestrator…" : undefined,
        statusHistory: [],
        replyText: "",
        thoughtText: "",
        toolCalls: [],
        artifacts: [],
      };
      add(t);
      router.push(`/?t=${t.chatId}`);
      if (!answer) {
        setText("");
        setAttached([]);
        setRouteOverride(null);
        setSizeOverride(null);
      }
    }
    const abort = new AbortController();
    // a chat turn has its own stop button; only a route call blocks the composer
    if (t.chatMode && !recall) streaming.set(t.id, abort);
    else setSending(true);
    try {
      if (t.chatMode && !recall) {
        const history = prior
          .filter((x) => x.replyText)
          .slice(-4)
          .flatMap((x) => [
            { role: "user" as const, content: x.prompt },
            { role: "assistant" as const, content: x.replyText ?? "" },
          ]);
        let done: string | null = null;
        await streamChat(
          { prompt: t.prompt, document_ids: t.contextDocumentIds ?? t.documentIds, history, reviewed_document_ids: reviewed, mode: "agentic", size: t.size, specialist: answer ? answer.specialist ?? null : agent },
          {
            onStatus: (ev) =>
              update(t.id, (cur) => {
                const msg = ev.message.trim();
                const hist = cur.statusHistory ?? [];
                return {
                  statusText: msg,
                  statusHistory: msg && hist[hist.length - 1] !== msg ? [...hist, msg] : hist,
                  statusLog: msg && hist[hist.length - 1] !== msg ? [...(cur.statusLog ?? []), { message: msg, at: Date.now() }] : cur.statusLog,
                };
              }),
            onDelta: (d) =>
              update(t.id, (cur) => ({ replyText: (cur.replyText ?? "") + d })),
            onThought: (d) =>
              update(t.id, (cur) => ({ thoughtText: (cur.thoughtText ?? "") + d })),
            onTool: (ev) =>
              update(t.id, (cur) => ({ toolCalls: applyToolEvent(cur.toolCalls ?? [], ev, Date.now()) })),
            onSection: (ev) =>
              update(t.id, (cur) => ({ sections: [...(cur.sections ?? []).filter((x) => x.id !== ev.id), ev] })),
            onRun: (ev) => {
              if (ev.run_id) {
                addRun(t.id, ev.run_id);
                remember(ev.run_id);
                if (ev.specialist || ev.parent_run_id || ev.parent_node_id) {
                  update(t.id, (cur) => ({
                    runSpecialists: ev.specialist ? { ...cur.runSpecialists, [ev.run_id]: ev.specialist } : cur.runSpecialists,
                    runParents: (ev.parent_run_id || ev.parent_node_id)
                      ? { ...cur.runParents, [ev.run_id]: { parentRunId: ev.parent_run_id, parentNodeId: ev.parent_node_id } }
                      : cur.runParents,
                  }));
                }
              }
              if (ev.result_id) {
                update(t.id, (cur) => ({
                  resultIds: cur.resultIds.includes(ev.result_id!)
                    ? cur.resultIds
                    : [...cur.resultIds, ev.result_id!],
                }));
              }
            },
            onArtifact: (art) =>
              update(t.id, (cur) => ({
                artifacts: (cur.artifacts ?? []).some((a) => a.artifact_id === art.artifact_id)
                  ? cur.artifacts
                  : [...(cur.artifacts ?? []), art],
              })),
            onError: (message) => update(t.id, { state: "failed", error: message }),
            onDone: (ev) => {
              done = ev.status;
            },
          },
          abort.signal,
        );
        update(t.id, (cur) => ({ ...endChat(cur, done), endedAt: Date.now() }));
      } else {
        try {
          const started = await startRunAsync(t.path, t.body);
          addRun(t.id, started.run_id);
          remember(started.run_id);
          update(t.id, { state: "answered" });
        } catch {
          const env = await postRun(t.path, t.body);
          addRun(t.id, env.run.run_id);
          remember(env.run.run_id);
          update(t.id, (cur) => ({
            state: "answered",
            resultIds: cur.resultIds.includes(env.result_id) ? cur.resultIds : [...cur.resultIds, env.result_id],
          }));
        }
      }
    } catch (err) {
      if (abort.signal.aborted) return; // stopped by the handler: the turn is already gone
      const message = err instanceof RouteNotServed
        ? `This API does not serve POST /v1${t.path}.`
        : err instanceof ApiError ? `${err.code}: ${err.message}` : err instanceof Error ? err.message : String(err);
      update(t.id, (cur) => ({ ...endChat({ ...cur, state: "failed" }, null), state: "failed", error: message, endedAt: Date.now() }));
    } finally {
      streaming.delete(t.id);
      setSending(false);
    }
  };

  // Answered questions go on as the next message; those given while a reply is being written
  // go together, once it has ended.
  useEffect(() => {
    if (!chatId || running || sending || !profile.data || !answers.some((a) => a.chatId === chatId)) return;
    const mine = takeAnswers(chatId);
    const given = { text: mine.map((a) => a.text).join("\n"), documentIds: mine.flatMap((a) => a.documentIds) };
    const specialist = mine[0]?.specialist;
    const target = specialist && mine.every((a) => a.specialist === specialist)
      && routes?.some((candidate) => candidate.specialist === specialist) ? specialist : null;
    queueMicrotask(() => void send({ answer: { ...given, specialist: target } }));
    // `send` is rebuilt every render; only a new answer or the end of a reply starts one
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [answers, chatId, running, sending, profile.data]);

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
      onStop={running && streaming.has(running.id) ? () => stop(running) : undefined}
      sending={sending || Boolean(running)}
      blocked={blocked}
      compact={Boolean(latest || recordedRun)}
      onUploadFiles={(files) => void handleUploadFiles(files)}
      uploading={uploading}
      liveChat={liveChat}
    />
  );
  const routeNotes = (
    <>
      {uploadError && <ErrorNotice error={uploadError} />}
      {noRoute && outcome && !outcome.ok && <RouteMiss reason={outcome.reason} unserved={outcome.unserved} routes={routes!} />}
      {!liveChat && outcome?.ok && !routeOverride && outcome.choice.unserved.length > 0 && (
        <p className="px-1 text-xs text-muted-foreground">Your words also mention {outcome.choice.unserved.join(", ").replace(/_/g, " ")}, which this API does not run.</p>
      )}
    </>
  );

  if (!latest && !recordedRun) {
    return (
      <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center gap-7 px-4 py-12">
        <h1 className="text-center text-[1.75rem] font-medium tracking-tight text-foreground">What should Amber review?</h1>
        <div className="flex flex-col gap-3">
          {composer}
          {routeNotes}
        </div>
        <Home threads={threads} onPick={setText} onForget={removeChat} routes={routes} />
      </main>
    );
  }

  return (
    <main className="flex h-[calc(100svh-3rem)] min-h-0 flex-none overflow-hidden">
      <div className="flex min-w-0 flex-1 flex-col">
        <Conversation className="min-h-0 flex-1">
          <ConversationContent className="mx-auto w-full max-w-3xl gap-6 px-4 py-6">
            {latest ? (
              turns.map((turn, i) => (
                <ThreadView
                  key={turn.id}
                  thread={turn}
                  // an answer may point back at a crop an earlier turn made
                  artifacts={turns.slice(0, i + 1).flatMap((x) => x.artifacts ?? [])}
                  documents={documents}
                  onContinue={() => void send({ recall: turn })}
                  sending={sending}
                  onOpenEvidence={setEvidence}
                  onInspectDoc={(documentId, page) => setEvidence({ documentId, page })}
                />
              ))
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
    <div className="route-miss text-sm" role="status">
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

function ThreadView({ thread, artifacts, documents, onContinue, sending, onOpenEvidence, onInspectDoc }: {
  thread: Thread; artifacts: NonNullable<Thread["artifacts"]>; documents?: PackageDocument[] | null; onContinue: () => void; sending: boolean; onOpenEvidence: (t: EvidenceTarget) => void; onInspectDoc: (docId: string, page: number) => void;
}) {
  const addRun = useThreads((s) => s.addRun);
  const update = useThreads((s) => s.update);
  const remember = useEventStore((s) => s.remember);
  const qc = useQueryClient();
  const [reportBody, setReportBody] = useState<HTMLDivElement | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState(false);
  const download = async () => {
    if (!reportBody || exporting) return;
    setExporting(true);
    setExportError(false);
    try {
      const envelopes = thread.resultIds
        .map((id) => qc.getQueryData?.<Envelope>(["result", id]))
        .filter((env): env is Envelope => Boolean(env));
      const reportDocs = thread.contextDocumentIds?.length
        ? (documents ?? []).filter((d) => thread.contextDocumentIds!.includes(d.document_id))
        : (documents ?? []);
      const effort = thread.size === "large" ? "Thorough" : thread.size === "small" ? "Quick" : "Standard";
      const report = await buildReport(reportBody, thread.prompt, thread.createdAt, artifacts, reportDocs, {
        envelopes,
        effort,
        runId: thread.runIds[0],
        allowedDocumentIds: reportDocs.map((d) => d.document_id),
      });
      const url = URL.createObjectURL(report);
      const link = document.createElement("a");
      link.href = url;
      link.download = "amber-assessment.html";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      setExportError(true);
    } finally {
      setExporting(false);
    }
  };
  const streams = useRunStreams(thread.chatMode ? thread.runIds : []);
  const decideTimedGate = async (
    hid: string,
    command: "approve_handoff" | "deny_handoff",
    runId: string,
  ): Promise<{ state: string; reason: string | null }> => {
    const res = await postControl({ command, run_id: runId, args: { handoff_id: hid } });
    const already = /already (released|denied)/.exec(res.reason ?? "");
    const verdict = res.state === "applied"
      ? (command === "approve_handoff" ? "released" : "denied")
      : (already?.[1] as "released" | "denied" | undefined);
    if (verdict) {
      update(thread.id, (cur) => ({ verdicts: { ...cur.verdicts, [hid]: verdict } }));
    }
    resumeRun(runId);
    return verdict && already ? { state: "applied", reason: null } : res;
  };
  const inFlight = thread.state === "sending";
  const index = useRunIndexWatch(inFlight && !thread.chatMode);
  const candidates = inFlight && !thread.chatMode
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
          <span className="text-xs text-muted-foreground">
            {thread.chatMode
              ? `live AI orchestrator · ${thread.size === "large" ? "thorough" : thread.size === "small" ? "quick" : "standard"}`
              : `sent to ${routeTitle({ kind: thread.path.startsWith("/suite/") ? "suite" : "tool", path: thread.path, specialist: thread.path.split("/")[1] ?? null, name: thread.routeName, summary: null })} · ${thread.size}`}
          </span>
        </div>
        {thread.chatMode && (
          <AgentActivity
            inFlight={inFlight}
            unfinished={thread.state === "failed" || thread.state === "incomplete"}
            statusText={thread.statusText}
            statusHistory={thread.statusHistory}
            statusLog={thread.statusLog}
            thoughtText={thread.thoughtText}
            toolCalls={thread.toolCalls}
            startedAt={Date.parse(thread.createdAt)}
            endedAt={thread.endedAt}
            runs={thread.runIds.map((runId) => ({
              runId,
              specialist: thread.runSpecialists?.[runId],
              parentRunId: thread.runParents?.[runId]?.parentRunId,
              parentNodeId: thread.runParents?.[runId]?.parentNodeId,
            }))}
            streams={streams}
            verdicts={thread.verdicts}
            onGateVerdict={decideTimedGate}
            renderAgent={(runId, face) => <AgentRun runId={runId} face={face} resultIds={thread.resultIds} onOpenEvidence={onOpenEvidence} />}
          />
        )}
        {thread.chatMode && !thread.replyText && inFlight && (thread.sections?.length ?? 0) > 0 && (
          <MessageContent className="w-full max-w-full">
            <p className="text-xs text-muted-foreground" role="status">Ready so far, from your documents. The verdict is still being written.</p>
            <MarkdownMessage text={thread.sections!.map((x) => x.markdown).join("\n\n")} documents={documents} />
          </MessageContent>
        )}
        {thread.chatMode && thread.replyText && (
          <MessageContent className="w-full max-w-full">
            <div ref={setReportBody}><MarkdownMessage
              text={thread.replyText}
              streaming={inFlight}
              artifacts={artifacts}
              documents={documents}
              onOpenEvidence={(t) => onInspectDoc(t.document_id, t.page)}
            /></div>
            {thread.state === "answered" && <button type="button" className="btn" disabled={exporting} onClick={() => void download()}>
              {exporting ? "Preparing report…" : "Download report"}
            </button>}
            {exportError && <p role="alert">The report could not be downloaded.</p>}
          </MessageContent>
        )}
        {thread.chatMode && thread.artifacts && thread.artifacts.length > 0 && (
          <details className="group/crops w-full">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground">
              <ChevronRight className="size-3.5 transition-transform group-open/crops:rotate-90" aria-hidden="true" />
              {thread.artifacts.length} evidence crop{thread.artifacts.length === 1 ? "" : "s"}
            </summary>
            <div className="mt-2 grid grid-cols-1 gap-2.5 sm:grid-cols-2" aria-label="Visual evidence previews">
              {thread.artifacts.map((art) => (
                <button
                  key={art.artifact_id}
                  type="button"
                  className="group overflow-hidden rounded-xl border border-border/80 bg-card text-left transition-colors hover:border-primary/60"
                  onClick={() => {
                    if (art.document_id) onInspectDoc(art.document_id, art.page ?? 1);
                  }}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={art.url} alt={art.caption ?? art.artifact_id} loading="lazy" className="max-h-52 w-full bg-black/30 object-contain" />
                  {art.caption && (
                    <p className="border-t border-border/60 px-2.5 py-1.5 text-xs text-muted-foreground group-hover:text-foreground">
                      {art.caption}
                    </p>
                  )}
                </button>
              ))}
            </div>
          </details>
        )}
        {thread.chatMode && (
          <TurnAsks
            showTimed={false}
            runIds={thread.runIds}
            resultIds={thread.resultIds}
            onContinued={(result, earlierFindingIds, earlierOpenItemIds) => {
              addRun(thread.id, result.run.run_id);
              remember(result.run.run_id);
              update(thread.id, (cur) => {
                if (cur.resultIds.includes(result.result_id)) return {};
                const seen = new Set([...earlierFindingIds, ...(cur.handoffFindingIds ?? [])]);
                const findings = result.findings.filter((f) => !seen.has(f.finding_id));
                const evidence = new Map(result.evidence.map((item) => [item.evidence_id, item]));
                const lines = findings.map((f) => {
                  const citations = new Set(f.evidence_ids.flatMap((id) => {
                    const item = evidence.get(id);
                    return item?.verified && item.document_id && item.locator
                      ? [`[[${item.document_id}, p.${item.locator.page}]]`] : [];
                  }));
                  return `- ${f.statement} ${[...citations].join(" ")} (${f.finding_id})`;
                });
                const gaps = result.open_items
                  .filter((item) => item.reason_code !== "POLICY_DECISION_NEEDED"
                    && !earlierOpenItemIds.has(item.open_item_id))
                  .map((item) => `- Evidence gap. ${item.needed}`);
                const text = [...lines, ...gaps, ...result.errors.map((error) => error.message)].join("\n")
                  || result.summary;
                return {
                  resultIds: [...cur.resultIds, result.result_id],
                  handoffFindingIds: [...(cur.handoffFindingIds ?? []), ...findings.map((f) => f.finding_id)],
                  replyText: `${cur.replyText ?? ""}\n\n### Handoff results\n\n${text}`,
                };
              });
            }}
            verdicts={thread.verdicts}
            onVerdict={(hid, v) => update(thread.id, (cur) => ({ verdicts: { ...cur.verdicts, [hid]: v } }))}
          />
        )}
        {thread.state === "incomplete" && (
          <p className="text-sm text-warn" role="status">
            Not fully answered: Amber stopped before finishing this request. Treat what is above as partial.
          </p>
        )}
        {thread.state === "failed" && (thread.chatMode || thread.runIds.length === 0) && <ErrorNotice error={thread.error} />}
        {!thread.chatMode && thread.runIds.map((id, i) => (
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
        {thread.state === "failed" && !thread.chatMode && thread.runIds.length > 0 && <ErrorNotice error={thread.error} />}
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
  const chats = chatsOf(threads);
  const lastRuns = threads.map((t) => t.runIds[t.runIds.length - 1] ?? "").filter(Boolean);
  const states = useServerRunStates(lastRuns);
  const stateOf = new Map(lastRuns.map((id, i) => [id, states[i]?.data]));
  const index = useRunIndex();
  const mine = new Set(threads.flatMap((t) => t.runIds));
  const others = (index.data?.runs ?? []).map((r) => r.run_id).filter((id) => !mine.has(id)).reverse().slice(0, 6);
  const recent = chats.slice(0, 3);
  return (
    <div className="flex flex-col gap-12">
      <section aria-label="Suggested requests" className="-mt-3">
        <Suggestions className="w-full flex-wrap justify-center">
          {SUGGESTIONS.map(({ label, prompt }) => {
            const o = routes ? routePrompt(prompt, routes) : null;
            return (
              <Suggestion
                key={label}
                suggestion={prompt}
                disabled={o !== null && !o.ok}
                title={o !== null && !o.ok ? "Not available on this API" : prompt}
                onClick={(v) => { onPick(v); document.getElementById("ask-input")?.focus(); }}
                className="px-3.5 font-normal text-muted-foreground hover:text-foreground"
              >
                {label}
              </Suggestion>
            );
          })}
        </Suggestions>
      </section>

      {recent.length > 0 && (
        <section aria-labelledby="threads-h" className="flex flex-col gap-1">
          <h2 id="threads-h" className="text-xs font-medium text-muted-foreground">Recent</h2>
          <ul className="history -mx-2 flex flex-col">
            {recent.map(({ id, turns }) => {
              const first = turns[0]!;
              const t = turns[turns.length - 1]!;
              const last = t.runIds[t.runIds.length - 1];
              return (
                <li key={id} className="group flex items-center gap-3 rounded-lg px-2 py-1 hover:bg-accent/60">
                  <Link href={`/?t=${id}`} className="min-w-0 flex-1 truncate py-1 text-sm">{first.prompt}</Link>
                  <ThreadMark thread={t} run={last ? stateOf.get(last) : undefined} />
                  <time dateTime={t.createdAt} title={new Date(t.createdAt).toLocaleString()} className="shrink-0 text-xs tabular-nums text-muted-foreground">
                    {new Date(t.createdAt).toLocaleDateString(undefined, { day: "numeric", month: "short" })}
                  </time>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="size-7 text-muted-foreground [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover:opacity-100 [@media(hover:hover)]:focus-visible:opacity-100"
                    onClick={() => onForget(id)}
                    aria-label={`Remove "${first.prompt.slice(0, 40)}" from this desk`}
                  >
                    <Trash2 className="size-4" aria-hidden="true" />
                  </Button>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {others.length > 0 && (
        <details className="group/runs text-xs text-muted-foreground">
          <summary className="flex w-fit cursor-pointer list-none items-center gap-1.5 hover:text-foreground">
            <History className="size-3.5" aria-hidden="true" /> Runs recorded on this server ({others.length})
            <ChevronRight className="size-3.5 group-open/runs:rotate-90" aria-hidden="true" />
          </summary>
          <ul className="history history-runs mt-2 flex flex-wrap gap-2">
            {others.map((id) => (
              <li key={id}><Link href={`/?run=${encodeURIComponent(id)}`} className="inline-flex rounded-md border px-2 py-1 font-mono hover:bg-accent hover:text-foreground">{id}</Link></li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

/** Only what is not the ordinary case: a finished, answered thread carries no badge. */
function ThreadMark({ thread, run }: { thread: Thread; run?: { status: string; paused?: boolean } }) {
  if (thread.state === "incomplete") return <StatusChip status="partial" label="incomplete" />;
  if (thread.chatMode && thread.state === "failed") return <StatusChip status="error" label="failed" />;
  if (run) {
    const status = run.paused ? "paused" : run.status;
    return status === "complete" ? null : <StatusChip status={status} />;
  }
  if (thread.state === "failed") return <StatusChip status="error" label="failed" />;
  return thread.state === "sending" ? <StatusChip status="running" /> : null;
}
