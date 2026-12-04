import { events, stateOf } from "@/test/fixtures";
import { formatMs, laneDepths, locatePlan, tickStep } from "./plan-lines";

describe("locatePlan", () => {
  it("books each recorded mark on its node's lane, on one time scale", () => {
    const evs = events("console_review");
    const plan = locatePlan(evs, stateOf("console_review"));
    expect(plan.lanes).toHaveLength(1);
    const lane = plan.lanes[0]!;
    expect(lane.specialist).toBe("bid_leveling");
    expect(lane.paint).toBe("blue");
    expect(lane.steps.map((s) => s.name)).toEqual(["list", "read", "cite"]);
    expect(lane.steps.every((s) => s.end !== null)).toBe(true);
    expect(lane.tools.map((t) => t.label)).toEqual(["list_documents", "read_page", "cite"]);
    expect(lane.tools[0]!.dur).toBe(12);
    expect(lane.models).toHaveLength(1);
    expect(lane.models[0]).toMatchObject({ tokensIn: 1840, tokensOut: 212, dur: 930, label: "mid · replay-mid" });
    expect(lane.checks).toHaveLength(2);
    expect(lane.checks[0]!.checks).toEqual([["V1", "pass"], ["V2", "pass"], ["V3", "pass"], ["V4", "skip"], ["V5", "skip"]]);
    expect(lane.findings).toHaveLength(2);
    expect(lane.gates).toHaveLength(1);
    expect(lane.start).toBe(0);
    expect(lane.end).toBe(1050);
    // the model call ran 930 ms from 350 ms, past the last step: the scale covers it
    expect(plan.end).toBe(1280);
  });

  it("leaves a step open while it runs, and closes it with the node", () => {
    const evs = events("console_review");
    const upToRead = evs.filter((e) => e.seq <= 8);
    const open = locatePlan(upToRead, stateOf("console_review", 8)).lanes[0]!;
    expect(open.steps.at(-1)).toMatchObject({ name: "read", end: null, status: "running" });
    expect(open.end).toBeNull();
  });

  it("draws a handoff target that is not in the plan as a ghost lane from its source", () => {
    const plan = locatePlan(events("gated_handoff"), stateOf("gated_handoff"));
    const ghost = plan.lanes.find((l) => l.ghost);
    expect(ghost?.specialist).toBe("lead_time_prediction");
    expect(ghost?.status).toBe("requested");
    expect(ghost?.from).toHaveLength(1);
    expect(laneDepths(plan.lanes).get(ghost!.nodeId)).toBe(1);
  });

  it("gives two lanes the same specialist paint only once per run", () => {
    const plan = locatePlan(events("gated_handoff"), stateOf("gated_handoff"));
    const paints = plan.lanes.map((l) => l.paint);
    expect(new Set(paints).size).toBe(paints.length);
  });

  it("has no lanes before a plan is recorded", () => {
    expect(locatePlan([], stateOf("pause_resume", 0)).lanes).toEqual([]);
  });
});

describe("scale helpers", () => {
  it("picks readable ticks and units", () => {
    expect(tickStep(1300)).toBe(250);
    expect(tickStep(42_000)).toBe(10_000);
    expect(formatMs(930)).toBe("930 ms");
    expect(formatMs(1280)).toBe("1.28 s");
    expect(formatMs(95_000)).toBe("1 min 35 s");
  });
});
