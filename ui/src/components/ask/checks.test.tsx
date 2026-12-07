import { fireEvent, render, screen, within } from "@testing-library/react";
import { checkStatuses } from "@/lib/checks";
import { describe as describeEvent } from "@/components/TraceTimeline";
import { events, stateOf } from "@/test/fixtures";
import { WorkLog } from "./WorkLog";

// What the real verifier records (core/verifier CheckResult); the recorded fixtures hold plain strings.
const real = { V1: { status: "pass", reason: null, repairable: false }, V2: { status: "fail", reason: "quote not found", repairable: true } };

describe("verifier checks recorded as objects", () => {
  it("reads the status of both recorded shapes", () => {
    expect(checkStatuses(real)).toEqual({ V1: "pass", V2: "fail" });
    expect(checkStatuses({ V3: "skip" })).toEqual({ V3: "skip" });
    expect(checkStatuses(undefined)).toEqual({});
  });

  it("renders them in the work log and the trace line", () => {
    const base = events("gated_handoff");
    const evs = base.map((e) => (e.kind === "verifier.result" ? { ...e, payload: { ...e.payload, checks: real } } : e));
    const state = stateOf("gated_handoff");
    render(<WorkLog runId={state.run_id} events={evs} state={state} />);
    const log = screen.getByRole("list", { name: "Specialist work" });
    for (const t of within(log).queryAllByRole("button", { expanded: false })) fireEvent.click(t);
    expect(within(log).getAllByLabelText("Verifier checks").length).toBeGreaterThan(0);
    const verified = evs.find((e) => e.kind === "verifier.result")!;
    expect(describeEvent(verified)).toContain("V2 fail");
    expect(describeEvent(verified)).not.toContain("[object");
  });
});
