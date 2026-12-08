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
    const { container } = render(<AgentActivity inFlight={false} toolCalls={[{ tool: "agent:reviewer_challenger", status: "done", detail }]} />);
    const card = container.querySelector<HTMLDetailsElement>("details.agent")!;
    card.open = true;
    fireEvent(card, new Event("toggle"));
    const out = screen.getByRole("region", { name: /reviewer challenger output/i, hidden: true });
    expect(out).toHaveAttribute("tabindex", "0");
    expect(out.className).toMatch(/overflow-y-auto/);
    expect(out).toHaveTextContent("LAST-LINE");
  });
});

describe("AgentActivity working log", () => {
  it("is one closed line that times each step; a specialist is a card read only once the log opens", () => {
    const t0 = Date.parse("2026-12-01T00:00:00Z");
    const renderAgent = vi.fn((runId: string, face: { name: string; time: string }) => <p>agent {runId} {face.name} {face.time}</p>);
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
        renderAgent={renderAgent}
      />,
    );
    const log = container.querySelector("details")!;
    expect(log.open).toBe(false);
    expect(log.querySelector("summary")).toHaveTextContent("Worked for 2m 05s · 1 specialist");
    expect(screen.getByText("Running 1 specialists")).toBeInTheDocument();
    expect(screen.getByText("12s")).toBeInTheDocument();
    expect(screen.getByText(/Specialist agent/)).toBeInTheDocument();
    expect(screen.getByText("×2")).toBeInTheDocument();
    expect(screen.getByText("3s")).toBeInTheDocument();
    expect(renderAgent).not.toHaveBeenCalled();
    log.open = true;
    fireEvent(log, new Event("toggle"));
    expect(screen.getByText("agent RUN-1 Lead time 12s")).toBeInTheDocument();
  });
});

describe("AgentActivity agents", () => {
  it("shows a sub-agent as a workspace with its task, apart from a plain tool line", () => {
    const { container } = render(
      <AgentActivity
        inFlight={false}
        toolCalls={[
          {
            tool: "agent:quote_reader", status: "done", model_id: "model-x", detail: "Reads 28 weeks.",
            args: { task: "Read the quote for delivery wording.", document_ids: ["DOC-1", "DOC-2"] },
          },
          { tool: "list_documents", status: "done", detail: "two files" },
        ]}
      />,
    );
    const card = container.querySelector<HTMLDetailsElement>("details.agent")!;
    expect(container.querySelectorAll("details.agent")).toHaveLength(1);
    expect(card.querySelector("summary")).toHaveTextContent("Sub-agent · Read the quote for delivery wording.");
    expect(screen.queryByText("Reads 28 weeks.")).not.toBeInTheDocument();
    card.open = true;
    fireEvent(card, new Event("toggle"));
    expect(screen.getByText("2 documents handed to it")).toBeInTheDocument();
    expect(screen.getByText("Reads 28 weeks.")).toBeInTheDocument();
  });
});
