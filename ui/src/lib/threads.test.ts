import { applyToolEvent, endChat, settleReloaded, type Thread } from "./threads";

const thread = (over: Partial<Thread> = {}) =>
  ({ id: "THR-1", state: "sending", chatMode: true, runIds: [], toolCalls: [], error: null, ...over }) as unknown as Thread;

describe("applyToolEvent", () => {
  it("keeps parallel calls to one tool apart by call_id", () => {
    let calls = applyToolEvent([], { tool: "agent:a", status: "running", call_id: "1" });
    calls = applyToolEvent(calls, { tool: "agent:a", status: "running", call_id: "2" });
    calls = applyToolEvent(calls, { tool: "agent:a", status: "done", call_id: "1" });
    expect(calls.map((c) => [c.call_id, c.status])).toEqual([["1", "done"], ["2", "running"]]);
  });

  it("replaces the tool's running card when there is no call_id", () => {
    const calls = applyToolEvent(applyToolEvent([], { tool: "t", status: "running" }), { tool: "t", status: "done" });
    expect(calls).toEqual([{ tool: "t", status: "done" }]);
  });
});

describe("endChat", () => {
  it.each([["ok", "answered"], ["incomplete", "incomplete"], ["error", "failed"], [null, "failed"]] as const)(
    "reads chat.done %s as %s",
    (done, state) => expect(endChat(thread(), done).state).toBe(state),
  );

  it("keeps a failure already reported and stops running cards", () => {
    const patch = endChat(thread({ state: "failed", toolCalls: [{ tool: "t", status: "running" }] }), "ok");
    expect(patch).toEqual({ toolCalls: [{ tool: "t", status: "error" }] });
  });
});

describe("settleReloaded", () => {
  it("does not leave a reloaded thread sending", () => {
    expect(settleReloaded(thread({ replyText: "part" }))).toMatchObject({ state: "failed", replyText: "part" });
    expect(settleReloaded(thread({ chatMode: false, runIds: ["RUN-1"] })).state).toBe("answered");
    expect(settleReloaded(thread({ state: "incomplete" })).state).toBe("incomplete");
  });

  it("applies on load from this desk's storage", async () => {
    localStorage.setItem("amber-console.threads", JSON.stringify({ state: { threads: [thread()] }, version: 0 }));
    const { useThreads } = await import("./threads");
    await useThreads.persist.rehydrate();
    expect(useThreads.getState().threads[0]!.state).toBe("failed");
  });
});
