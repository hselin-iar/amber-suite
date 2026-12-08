import type { RunEvent } from "@/contract";
import { agentRunView } from "./agent-run";

const at = (seq: number, s: number, kind: string, payload: object) =>
  ({ seq, ts: new Date(Date.parse("2026-12-01T00:00:00Z") + s * 1000).toISOString(), kind, payload }) as unknown as RunEvent;

describe("agentRunView", () => {
  it("places each call by when it ran and tallies what the agent did", () => {
    const view = agentRunView([
      at(1, 4, "llm.call", { model_id: "m", latency_ms: 4000 }),
      at(2, 6, "tool.call", { tool: "x.find_offers", duration_ms: 1000 }),
      at(3, 8, "verifier.result", { checks: { V1: "pass", V2: "fail" } }),
      at(4, 10, "finding.emitted", { finding_id: "F-1" }),
    ]);
    expect(view.spanMs).toBe(10_000);
    expect(view.marks.map((m) => [m.lane, m.left, m.width, m.tone])).toEqual([
      ["model", 0, 40, undefined], ["tools", 50, 10, undefined], ["checks", 80, 0, "bad"], ["found", 100, 0, undefined],
    ]);
    expect(view).toMatchObject({ modelCalls: 1, toolCalls: 1, checks: 2, checksFailed: 1, findings: 1, models: [["m", 1]] });
    expect(view.doing).toBe("Recorded a finding");
  });

  it("spaces marks in recorded order when no time passed between them", () => {
    const view = agentRunView([at(1, 0, "finding.emitted", {}), at(2, 0, "finding.emitted", {})]);
    expect(view.spanMs).toBe(0);
    expect(view.marks.map((m) => m.left)).toEqual([0, 50]);
  });
});
