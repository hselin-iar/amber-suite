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
