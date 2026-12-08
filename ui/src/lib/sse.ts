/**
 * Run event streams: a native EventSource per run (`GET /v1/runs/{id}/events`) feeding a zustand
 * event store (DOC3-overall §3.11, CR-overall-34).
 *
 * Resume: every SSE frame carries `id: <seq>`, so a dropped connection that the browser reopens
 * sends `Last-Event-ID` and the server continues after it; a stream this module reopens itself
 * (after the run finished, or after a control) passes `after_seq=<last seq>`. The store drops any
 * event whose seq it already holds, so overlap on resume never double-counts. Frames are named by
 * kind (`event: step.started`), so the source listens for every core kind plus the domain kinds the
 * panel registry declares.
 */
import { useEffect, useMemo } from "react";
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import type { RunEvent } from "@/contract";
import { CORE_EVENT_KINDS } from "./event-kinds";
import { fold, type RunState } from "./reducer";

export type Connection = "idle" | "connecting" | "open" | "closed";

export interface RunStream {
  events: RunEvent[];
  lastSeq: number;
  connection: Connection;
  finished: boolean;
}

const EMPTY: RunStream = { events: [], lastSeq: 0, connection: "idle", finished: false };
const RECENT_MAX = 30;

interface EventStore {
  runs: Record<string, RunStream>;
  /** Runs this desk has opened, newest first (kept in localStorage; there is no list route). */
  recent: string[];
  ingest: (runId: string, events: RunEvent[]) => void;
  setConnection: (runId: string, connection: Connection) => void;
  remember: (runId: string) => void;
  forget: (runId: string) => void;
}

export const useEventStore = create<EventStore>()(
  persist(
    (set) => ({
      runs: {},
      recent: [],
      ingest: (runId, incoming) =>
        set((s) => {
          const cur = s.runs[runId] ?? EMPTY;
          const seen = new Set(cur.events.map((e) => e.seq));
          const fresh = incoming.filter((e) => e.run_id === runId && !seen.has(e.seq));
          if (fresh.length === 0) return s;
          const events = [...cur.events, ...fresh].sort((a, b) => a.seq - b.seq);
          const last = events[events.length - 1];
          return {
            runs: {
              ...s.runs,
              [runId]: {
                ...cur,
                events,
                lastSeq: last ? last.seq : 0,
                finished: cur.finished || fresh.some((e) => e.kind === "run.finished"),
              },
            },
          };
        }),
      setConnection: (runId, connection) =>
        set((s) => ({
          runs: { ...s.runs, [runId]: { ...(s.runs[runId] ?? EMPTY), connection } },
        })),
      remember: (runId) =>
        set((s) =>
          s.recent[0] === runId
            ? s
            : { recent: [runId, ...s.recent.filter((r) => r !== runId)].slice(0, RECENT_MAX) },
        ),
      forget: (runId) => set((s) => ({ recent: s.recent.filter((r) => r !== runId) })),
    }),
    {
      name: "amber-console.recent-runs",
      storage: createJSONStorage(() => localStorage),
      partialize: (s) => ({ recent: s.recent }),
    },
  ),
);

// --- connections -------------------------------------------------------------------------------

export const API_BASE = "/api/v1";

/** Domain kinds (`domain.<specialist_id>.<name>`) the stream should listen for; set by panels. */
const extraKinds = new Set<string>();
export function listenForKinds(kinds: Iterable<string>): void {
  for (const k of kinds) extraKinds.add(k);
}

interface Conn {
  source: EventSource;
  refs: number;
}
const conns = new Map<string, Conn>();

export function streamUrl(runId: string, afterSeq: number): string {
  const q = afterSeq > 0 ? `?after_seq=${afterSeq}` : "";
  return `${API_BASE}/runs/${encodeURIComponent(runId)}/events${q}`;
}

function open(runId: string): EventSource {
  const store = useEventStore.getState();
  const after = store.runs[runId]?.lastSeq ?? 0;
  if (typeof EventSource === "undefined") {
    store.setConnection(runId, "closed");
    return { readyState: 2, close() {} } as unknown as EventSource;
  }
  store.setConnection(runId, "connecting");
  const source = new EventSource(streamUrl(runId, after));
  const onFrame = (msg: MessageEvent<string>) => {
    let event: RunEvent;
    try {
      event = JSON.parse(msg.data) as RunEvent;
    } catch {
      return; // a heartbeat or a malformed frame carries no event
    }
    useEventStore.getState().ingest(runId, [event]);
    if (event.kind === "run.finished") {
      // The server ends the stream at run.finished; close so the browser does not retry, then
      // reopen once from the last seq to drain what was recorded after it (answers, stale and
      // recomputed findings). With nothing more to send the server ends that stream at once.
      source.close();
      useEventStore.getState().setConnection(runId, "closed");
      const conn = conns.get(runId);
      if (conn !== undefined && conn.source === source) conn.source = open(runId);
    }
  };
  for (const kind of [...CORE_EVENT_KINDS, ...extraKinds]) {
    source.addEventListener(kind, onFrame as EventListener);
  }
  source.onmessage = onFrame;
  source.onopen = () => useEventStore.getState().setConnection(runId, "open");
  source.onerror = () => {
    // CONNECTING: the browser retries with Last-Event-ID; CLOSED: the server refused (404).
    // A finished run's stream ends with nothing more to send: stop the browser's retries.
    const finished = useEventStore.getState().runs[runId]?.finished ?? false;
    if (finished) source.close();
    const state = source.readyState === EventSource.CLOSED ? "closed" : "connecting";
    useEventStore.getState().setConnection(runId, state);
  };
  return source;
}

/** Subscribe to a run's stream (ref-counted). Returns the unsubscribe function. */
export function connectRun(runId: string): () => void {
  const closedState = typeof EventSource === "undefined" ? 2 : EventSource.CLOSED;
  let conn = conns.get(runId);
  if (conn === undefined || conn.source.readyState === closedState) {
    conn = { source: open(runId), refs: conn?.refs ?? 0 };
    conns.set(runId, conn);
  }
  conn.refs += 1;
  const held = conn;
  return () => {
    held.refs -= 1;
    if (held.refs <= 0 && conns.get(runId) === held) {
      held.source.close();
      conns.delete(runId);
      useEventStore.getState().setConnection(runId, "closed");
    }
  };
}

/**
 * Reopen a closed stream from the last seq held (after a control: answers, stale and recompute
 * events can follow a finished run). An open stream is left alone.
 */
export function resumeRun(runId: string): void {
  const conn = conns.get(runId);
  if (conn === undefined) return;
  const closedState = typeof EventSource === "undefined" ? 2 : EventSource.CLOSED;
  if (conn.source.readyState !== closedState) return;
  conn.source = open(runId);
}

/** For tests. */
export function resetStreams(): void {
  for (const c of conns.values()) c.source.close();
  conns.clear();
  extraKinds.clear();
  useEventStore.setState({ runs: {}, recent: [] });
}

// --- hooks -------------------------------------------------------------------------------------

/** Subscribe while mounted; returns the run's stream (events, connection, finished). */
export function useRunStream(runId: string | null | undefined): RunStream {
  useEffect(() => {
    if (!runId) return undefined;
    useEventStore.getState().remember(runId);
    return connectRun(runId);
  }, [runId]);
  return useEventStore((s) => (runId ? (s.runs[runId] ?? EMPTY) : EMPTY));
}

/** Subscribe to several runs at once (Needs-you, Audit, What changed). */
export function useRunStreams(runIds: string[]): Record<string, RunStream> {
  const key = runIds.join("|");
  useEffect(() => {
    const offs = runIds.map((id) => connectRun(id));
    return () => offs.forEach((off) => off());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const runs = useEventStore((s) => s.runs);
  return useMemo(() => Object.fromEntries(runIds.map((id) => [id, runs[id] ?? EMPTY])), [key, runs]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** The run's state folded from its events (`lib/reducer.ts`), optionally at a past seq. */
export function useRunState(runId: string, events: RunEvent[], atSeq?: number): RunState {
  return useMemo(() => fold(events, { runId, atSeq }), [runId, events, atSeq]);
}
