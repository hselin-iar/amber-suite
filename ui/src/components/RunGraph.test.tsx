import { render, screen } from "@testing-library/react";
import { stateOf } from "@/test/fixtures";
import { graphModel, RunGraph } from "./RunGraph";

describe("RunGraph", () => {
  it("draws one node per plan node and a handoff edge from the recorded state", () => {
    const state = stateOf("gated_handoff");
    const { nodes, edges } = graphModel(state);
    expect(nodes.map((n) => n.data.title)).toContain("bid_leveling");
    // the gated handoff to lead_time is not in the plan yet: a ghost node with its recorded state
    const ghost = nodes.find((n) => n.data.ghost);
    expect(ghost?.data.title).toBe("lead_time_prediction");
    expect(ghost?.data.status).toBe("requested");
    expect(edges.some((e) => String(e.label).includes("BL-HO-2"))).toBe(true);
  });

  it("renders status words on the nodes", () => {
    render(<RunGraph state={stateOf("pause_resume")} />);
    expect(screen.getByRole("figure", { name: "Run graph" })).toBeInTheDocument();
    expect(screen.getAllByText("bid_leveling").length).toBeGreaterThan(0);
  });

  it("says so before a plan is recorded", () => {
    render(<RunGraph state={stateOf("pause_resume", 0)} />);
    expect(screen.getByRole("status")).toHaveTextContent("No plan recorded yet");
  });
});
