/**
 * Ask Amber threads: one entry per turn; turns that share a `chatId` are one conversation.
 * Each holds what the handler asked, what the console stand-in routed it to, and the run
 * ids the API answered with. Kept on this desk (localStorage); the API stores the runs themselves.
 * Nothing here is written by a specialist: a thread holds the handler's words and request ids only.
 */
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import type { ChatArtifact, ChatToolEvent } from "./api";
import type { Size } from "./ask-router";

export interface Thread {
  id: string;
  prompt: string;
  createdAt: string;
  /** request path under /v1, the route name, and the size the handler sent */
  path: string;
  routeName: string;
  size: Size;
  documentIds: string[];
  /** the exact body sent; a re-call after a gate decision posts it again (same request_id) */
  body: Record<string, unknown>;
  requestId: string;
  /** runs known before the request was sent (so a new run in the index can be attributed) */
  before: string[];
  runIds: string[];
  resultIds: string[];
  /** "incomplete": the stream finished but the request was not fully answered */
  state: "sending" | "answered" | "incomplete" | "failed";
  error: string | null;
  /** handoff gate verdicts the coordinator applied for this thread (by handoff id) */
  verdicts: Record<string, "released" | "denied">;
  handoffFindingIds?: string[];
  /** Live AI orchestrator state (`POST /v1/chat`) */
  chatMode?: boolean;
  statusText?: string;
  statusHistory?: string[];
  replyText?: string;
  thoughtText?: string;
  toolCalls?: ChatToolEvent[];
  artifacts?: ChatArtifact[];
  /** the conversation this turn belongs to; a first turn names itself */
  chatId?: string;
  /** every document the conversation holds as of this turn (`documentIds` are the ones it added) */
  contextDocumentIds?: string[];
  statusLog?: { message: string; at: number }[];
  /** the specialist runs this turn started, in order */
  runSpecialists?: Record<string, string>;
  /** parent run / node ids for child specialist runs */
  runParents?: Record<string, { parentRunId?: string; parentNodeId?: string }>;
  /** parts of the answer received before the whole answer */
  sections?: { id: string; markdown: string }[];
  endedAt?: number;
}

export const chatOf = (t: Thread) => t.chatId ?? t.id;

export interface Chat {
  id: string;
  /** oldest first */
  turns: Thread[];
}

/** The conversations on this desk, the one used last first. */
export function chatsOf(threads: Thread[]): Chat[] {
  const by = new Map<string, Thread[]>();
  for (const t of threads) by.set(chatOf(t), [...(by.get(chatOf(t)) ?? []), t]);
  const latest = (c: Chat) => c.turns[c.turns.length - 1]!.createdAt;
  return [...by.entries()]
    .map(([id, turns]) => ({ id, turns: [...turns].sort((a, b) => a.createdAt.localeCompare(b.createdAt)) }))
    .sort((a, b) => latest(b).localeCompare(latest(a)));
}

/** One card per call: keyed by `call_id` when the server sends it, else the tool's running card. */
export function applyToolEvent(calls: ChatToolEvent[], ev: ChatToolEvent, now?: number): ChatToolEvent[] {
  const same = (c: ChatToolEvent) =>
    ev.call_id ? c.call_id === ev.call_id : !c.call_id && c.tool === ev.tool && c.status === "running";
  const at = calls.findIndex(same);
  const before = at < 0 ? undefined : calls[at];
  const next: ChatToolEvent =
    now === undefined
      ? ev
      : {
          ...ev,
          args: ev.args ?? before?.args,
          startedAt: before?.startedAt ?? now,
          ...(ev.status === "running" ? {} : { endedAt: now }),
        };
  if (ev.call_id) return at < 0 ? [...calls, next] : calls.map((c, i) => (i === at ? next : c));
  return [...calls.filter((c) => !same(c)), next];
}

const stopRunning = (calls: ChatToolEvent[] | undefined) =>
  calls?.map((c) =>
    c.status === "running" ? { ...c, status: "error", ...(c.startedAt ? { endedAt: Date.now() } : {}) } : c,
  );

/** The thread after its chat stream is over; `done` is `chat.done.status`, null when none arrived. */
export function endChat(t: Thread, done: string | null): Partial<Thread> {
  const toolCalls = stopRunning(t.toolCalls);
  if (t.state === "failed") return { toolCalls };
  if (done === "ok") return { state: "answered", toolCalls };
  if (done === "incomplete") return { state: "incomplete", toolCalls };
  const error = done === null ? "The answer stream ended before it finished." : "Amber could not answer this request.";
  return { state: "failed", error, toolCalls };
}

/** A thread still "sending" when the desk is loaded has lost the call that would have finished it. */
export function settleReloaded(t: Thread): Thread {
  if (t.state !== "sending") return t;
  if (!t.chatMode && t.runIds.length > 0) return { ...t, state: "answered" };
  return { ...t, state: "failed", error: "The page was reloaded before the answer arrived.", toolCalls: stopRunning(t.toolCalls) };
}

/** An answer to a specialist's question, waiting to be sent as its conversation's next message. */
export interface PendingAnswer {
  chatId: string;
  specialist?: string | null;
  text: string;
  documentIds: string[];
}

interface ThreadStore {
  threads: Thread[];
  answers: PendingAnswer[];
  queueAnswer: (a: PendingAnswer) => void;
  /** removes and returns one conversation's waiting answers */
  takeAnswers: (chatId: string) => PendingAnswer[];
  add: (t: Thread) => void;
  update: (id: string, patch: Partial<Thread> | ((t: Thread) => Partial<Thread>)) => void;
  addRun: (id: string, runId: string) => void;
  /** one turn */
  remove: (id: string) => void;
  removeChat: (chatId: string) => void;
}

const MAX = 80;

export const useThreads = create<ThreadStore>()(
  persist(
    (set, get) => ({
      threads: [],
      answers: [],
      queueAnswer: (a) => set((s) => ({ answers: [...s.answers, a] })),
      takeAnswers: (chatId) => {
        const mine = get().answers.filter((a) => a.chatId === chatId);
        set((s) => ({ answers: s.answers.filter((a) => !mine.includes(a)) }));
        return mine;
      },
      add: (t) => set((s) => ({ threads: [t, ...s.threads.filter((x) => x.id !== t.id)].slice(0, MAX) })),
      update: (id, patch) =>
        set((s) => ({
          threads: s.threads.map((t) => (t.id === id ? { ...t, ...(typeof patch === "function" ? patch(t) : patch) } : t)),
        })),
      addRun: (id, runId) =>
        set((s) => ({
          threads: s.threads.map((t) => (t.id === id && !t.runIds.includes(runId) ? { ...t, runIds: [...t.runIds, runId] } : t)),
        })),
      remove: (id) => set((s) => ({ threads: s.threads.filter((t) => t.id !== id) })),
      removeChat: (chatId) => set((s) => ({ threads: s.threads.filter((t) => chatOf(t) !== chatId) })),
    }),
    {
      name: "amber-console.threads",
      storage: createJSONStorage(() => localStorage),
      merge: (persisted, current) => {
        const saved = persisted as Partial<ThreadStore> | undefined;
        return { ...current, threads: (saved?.threads ?? []).map(settleReloaded), answers: saved?.answers ?? [] };
      },
    },
  ),
);

export function newId(prefix: string): string {
  const rand =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 20).toUpperCase()
      : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`.toUpperCase();
  return `${prefix}-${rand}`;
}

/** The structured request the stand-in fills; the prompt rides along only as the task label. */
export function askBody(opts: {
  requestId: string;
  prompt: string;
  documentIds: string[];
  size: Size;
  profileId: string;
}): Record<string, unknown> {
  return {
    schema_version: "1.0.0",
    request_id: opts.requestId,
    correlation_id: `COR-${opts.requestId.slice(4)}`,
    caller: "console",
    project_id: "P-1",
    package_id: null,
    document_ids: opts.documentIds,
    jurisdiction_profile_id: "private_us_conservative",
    deployment_profile_id: opts.profileId,
    mode: "OFFLINE_SNAPSHOT",
    snapshot_id: null,
    task: { label: opts.prompt.trim().slice(0, 200) },
    options: { response_format: "concise", max_findings: null, cursor: null, size_hint: opts.size },
  };
}
