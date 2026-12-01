import { act } from "@testing-library/react";
import type { RunEvent } from "@/contract";
import { events } from "@/test/fixtures";
import { connectRun, resetStreams, resumeRun, useEventStore } from "./sse";

class FakeSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  static all: FakeSource[] = [];
  readyState = FakeSource.OPEN;
  listeners = new Map<string, ((m: MessageEvent<string>) => void)[]>();
  onmessage: ((m: MessageEvent<string>) => void) | null = null;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {
    FakeSource.all.push(this);
  }
  addEventListener(kind: string, fn: (m: MessageEvent<string>) => void) {
    this.listeners.set(kind, [...(this.listeners.get(kind) ?? []), fn]);
  }
  close() {
    this.readyState = FakeSource.CLOSED;
  }
  send(e: RunEvent) {
    for (const fn of this.listeners.get(e.kind) ?? []) fn({ data: JSON.stringify(e) } as MessageEvent<string>);
  }
}

describe("run streams", () => {
  const evs = events("pause_resume");
  const runId = evs[0]!.run_id;
  beforeEach(() => {
    FakeSource.all = [];
    vi.stubGlobal("EventSource", FakeSource);
    resetStreams();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("listens for every kind, drops seqs it holds, and resumes after the last seq", () => {
    const off = connectRun(runId);
    const src = FakeSource.all[0]!;
    expect(src.url).toBe(`/api/v1/runs/${runId}/events`);
    expect(src.listeners.has("step.started")).toBe(true);
    act(() => {
      for (const e of evs.slice(0, 6)) src.send(e);
      for (const e of evs.slice(2, 4)) src.send(e); // overlap on a resume
    });
    expect(useEventStore.getState().runs[runId]!.events.map((e) => e.seq)).toEqual([1, 2, 3, 4, 5, 6]);
    off();
    expect(src.readyState).toBe(FakeSource.CLOSED);
    connectRun(runId);
    expect(FakeSource.all[1]!.url).toBe(`/api/v1/runs/${runId}/events?after_seq=6`);
  });

  it("closes at run.finished, drains once, and reopens on resume", () => {
    connectRun(runId);
    const src = FakeSource.all[0]!;
    act(() => {
      for (const e of evs) src.send(e);
    });
    const last = evs[evs.length - 1]!.seq;
    expect(src.readyState).toBe(FakeSource.CLOSED);
    expect(useEventStore.getState().runs[runId]!.finished).toBe(true);
    const drain = FakeSource.all[1]!;
    expect(drain.url).toBe(`/api/v1/runs/${runId}/events?after_seq=${last}`);
    act(() => drain.onerror?.()); // the server has nothing more: no retry loop
    expect(drain.readyState).toBe(FakeSource.CLOSED);
    resumeRun(runId);
    expect(FakeSource.all[2]!.url).toBe(`/api/v1/runs/${runId}/events?after_seq=${last}`);
  });

  it("remembers the runs this desk opened, newest first", () => {
    const { remember } = useEventStore.getState();
    remember("RUN-A");
    remember("RUN-B");
    remember("RUN-A");
    expect(useEventStore.getState().recent).toEqual(["RUN-A", "RUN-B"]);
  });
});
