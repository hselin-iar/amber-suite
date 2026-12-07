/**
 * Ask Amber threads: what the handler asked, what the console stand-in routed it to, and the run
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
  /** Live AI orchestrator state (`POST /v1/chat`) */
  chatMode?: boolean;
  statusText?: string;
  statusHistory?: string[];
  replyText?: string;
  thoughtText?: string;
  toolCalls?: ChatToolEvent[];
  artifacts?: ChatArtifact[];
}

/** One card per call: keyed by `call_id` when the server sends it, else the tool's running card. */
export function applyToolEvent(calls: ChatToolEvent[], ev: ChatToolEvent): ChatToolEvent[] {
  if (ev.call_id) {
    const at = calls.findIndex((c) => c.call_id === ev.call_id);
    return at < 0 ? [...calls, ev] : calls.map((c, i) => (i === at ? ev : c));
  }
  return [...calls.filter((c) => !(!c.call_id && c.tool === ev.tool && c.status === "running")), ev];
}

const stopRunning = (calls: ChatToolEvent[] | undefined) =>
  calls?.map((c) => (c.status === "running" ? { ...c, status: "error" } : c));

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

interface ThreadStore {
  threads: Thread[];
  add: (t: Thread) => void;
  update: (id: string, patch: Partial<Thread> | ((t: Thread) => Partial<Thread>)) => void;
  addRun: (id: string, runId: string) => void;
  remove: (id: string) => void;
}

const MAX = 40;

export const useThreads = create<ThreadStore>()(
  persist(
    (set) => ({
      threads: [],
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
    }),
    {
      name: "amber-console.threads",
      storage: createJSONStorage(() => localStorage),
      merge: (persisted, current) => {
        const saved = (persisted as Partial<ThreadStore> | undefined)?.threads ?? [];
        return { ...current, threads: saved.map(settleReloaded) };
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
