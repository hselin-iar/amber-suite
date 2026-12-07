import { fireEvent, render, screen } from "@testing-library/react";
import type { RunEvent } from "@/contract";
import { stateOf } from "@/test/fixtures";
import { AgentActivity } from "./AgentActivity";
import { WorkLog } from "./WorkLog";

const events: RunEvent[] = Array.from({ length: 130 }, (_, i) => ({
  seq: i + 1, ts: "2026-12-01T00:00:00Z", node_id: "N1", kind: "tool.call", payload: { tool: `syn_tool_${i + 1}` },
}) as unknown as RunEvent);

describe("WorkLog event log", () => {
  it("is one scroll region that loads older events on scrolling up", () => {
    const state = { ...stateOf("gated_handoff"), nodes: {} };
    const { container } = render(<WorkLog runId="RUN-1" events={events} state={state} />);
    fireEvent.click(screen.getByRole("button", { name: /Specialist|specialist|·|tool call/i, expanded: false }));
    const log = screen.getByRole("region", { name: /Event log/ });
    const rows = () => container.querySelectorAll(".wl-row").length;
    expect(screen.queryByText(/earlier event/)).toBeNull();
    expect(rows()).toBeLessThan(130);
    for (let i = 0; i < 5; i++) fireEvent.scroll(log, { target: { scrollTop: 0 } });
    expect(rows()).toBe(130);
  });
});

describe("AgentActivity reviewer output", () => {
  it("is a focusable scroll region holding the whole text", () => {
    const detail = `${"challenge line\n".repeat(200)}LAST-LINE`;
    render(<AgentActivity inFlight={false} toolCalls={[{ tool: "agent:reviewer_challenger", status: "done", detail }]} />);
    const out = screen.getByRole("region", { name: /reviewer challenger output/i, hidden: true });
    expect(out).toHaveAttribute("tabindex", "0");
    expect(out.className).toMatch(/overflow-y-auto/);
    expect(out).toHaveTextContent("LAST-LINE");
  });
});

describe("AgentActivity working log", () => {
  it("is one closed line that times each step and opens a specialist's run on demand", () => {
    const t0 = Date.parse("2026-12-01T00:00:00Z");
    const renderRun = vi.fn(() => <p>run inside</p>);
    const { container } = render(
      <AgentActivity
        inFlight={false}
        startedAt={t0}
        endedAt={t0 + 125_000}
        statusLog={[{ message: "[Standard (medium)] Running 1 specialists...", at: t0 + 1000 }]}
        toolCalls={[
          { tool: "lead_time_prediction", status: "done", run_id: "RUN-1", startedAt: t0 + 2000, endedAt: t0 + 14_000 },
          { tool: "crop_evidence_image", status: "done", startedAt: t0 + 15_000, endedAt: t0 + 16_000 },
          { tool: "crop_evidence_image", status: "done", startedAt: t0 + 16_000, endedAt: t0 + 18_000 },
        ]}
        runs={[{ runId: "RUN-1", specialist: "lead_time_prediction" }]}
        renderRun={renderRun}
      />,
    );
    const log = container.querySelector("details")!;
    expect(log.open).toBe(false);
    expect(log.querySelector("summary")).toHaveTextContent("Worked for 2m 05s · 1 specialist");
    expect(screen.getByText("Running 1 specialists")).toBeInTheDocument();
    expect(screen.getByText("12s")).toBeInTheDocument();
    expect(screen.getByText("×2")).toBeInTheDocument();
    expect(screen.getByText("3s")).toBeInTheDocument();
    expect(renderRun).not.toHaveBeenCalled();
    const row = log.querySelector("details")!;
    row.open = true;
    fireEvent(row, new Event("toggle"));
    expect(screen.getByText("run inside")).toBeInTheDocument();
  });
});
