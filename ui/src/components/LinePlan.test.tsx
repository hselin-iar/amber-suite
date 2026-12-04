import { fireEvent, render, screen } from "@testing-library/react";
import { events, stateOf } from "@/test/fixtures";
import { locatePlan } from "@/lib/plan-lines";
import { LinePlan } from "./LinePlan";
import { LocateTimeline } from "./LocateTimeline";

const planOf = (name: string, atSeq?: number) => {
  const evs = events(name).filter((e) => atSeq === undefined || e.seq <= atSeq);
  return locatePlan(evs, stateOf(name, atSeq));
};

describe("LinePlan", () => {
  it("draws one line per node with its status word, and a ghost line for the handoff", () => {
    render(<LinePlan plan={planOf("gated_handoff")} />);
    expect(screen.getByRole("figure", { name: "Call plan" })).toBeInTheDocument();
    expect(screen.getByText("bid_leveling")).toBeInTheDocument();
    const ghost = screen.getByRole("button", { name: /lead_time_prediction, requested/ });
    expect(ghost).toHaveAttribute("aria-label", expect.stringContaining("handoff not in the plan"));
  });

  it("selects a line by click or keyboard", () => {
    const onSelect = vi.fn();
    render(<LinePlan plan={planOf("console_review")} onSelect={onSelect} />);
    const line = screen.getByRole("button", { name: /bid_leveling, needs you, 3 of 3 steps finished/ });
    fireEvent.click(line);
    fireEvent.keyDown(line, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledTimes(2);
  });

  it("says so before a plan is recorded", () => {
    render(<LinePlan plan={planOf("pause_resume", 0)} />);
    expect(screen.getByRole("status")).toHaveTextContent("No plan recorded yet");
  });
});

describe("LocateTimeline", () => {
  it("links every recorded mark to its event in the trace", () => {
    render(<LocateTimeline runId="RUN-X" plan={planOf("console_review")} live={false} />);
    expect(screen.getByRole("figure", { name: "Locate timeline" })).toBeInTheDocument();
    const model = screen.getByRole("link", { name: /Model call mid · replay-mid, 1840 tokens in, 212 out/ });
    expect(model).toHaveAttribute("href", "/runs/RUN-X/trace?step=8");
    expect(screen.getAllByRole("link", { name: /^Tool call / })).toHaveLength(3);
    expect(screen.getAllByRole("link", { name: /^Verifier on / })).toHaveLength(2);
    expect(screen.getByText(/end 1\.28 s/)).toBeInTheDocument();
  });

  it("shows a running step and the planned lanes as chalk", () => {
    render(<LocateTimeline runId="RUN-X" plan={planOf("console_review", 8)} live={false} />);
    expect(screen.getByRole("link", { name: "Step read, running" })).toBeInTheDocument();
  });
});
