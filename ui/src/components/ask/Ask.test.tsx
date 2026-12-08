import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { RunEvent } from "@/contract";
import { events, reviewEnvelope, stateOf } from "@/test/fixtures";
import { routePrompt } from "@/lib/ask-router";
import type { ServedRoute } from "@/lib/served-routes";
import { AgentActivity } from "./AgentActivity";
import { ItemContext } from "../ItemContext";
import { Composer, type ComposerProps } from "./Composer";
import { Gates } from "./Gates";
import { nodeBlocks, WorkLog } from "./WorkLog";

const ROUTES: ServedRoute[] = [
  { kind: "tool", path: "/bid_leveling/level_bids", specialist: "bid_leveling", name: "bid_leveling.level_bids", summary: null },
  { kind: "suite", path: "/suite/assess_package", specialist: null, name: "suite.assess_package", summary: null },
];

function composer(over: Partial<ComposerProps> = {}) {
  const outcome = routePrompt("level the bids", ROUTES);
  const props: ComposerProps = {
    value: "level the bids",
    onChange: vi.fn(),
    documents: [
      { document_id: "D-A", title: "Switchgear rated 480 V, 3 phase.", pages: 1, source: "toy wiring", original: false },
      { document_id: "D-SYN-TABLE60", title: "table60.pdf", pages: 1, source: "recorded review run", original: true },
    ],
    documentsNote: null,
    attached: ["D-A"],
    onToggleDocument: vi.fn(),
    routes: ROUTES,
    routesNote: null,
    outcome,
    route: outcome.ok ? outcome.choice.route : null,
    size: "medium",
    overridden: false,
    onRoute: vi.fn(),
    onSize: vi.fn(),
    onSend: vi.fn(),
    sending: false,
    blocked: null,
    ...over,
  };
  render(<Composer {...props} />);
  return props;
}

describe("Composer", () => {
  it("shows the stand-in's pick and the attached documents, and sends on the button and on cmd+enter", async () => {
    const p = composer();
    expect(screen.getByText("Bid leveling", { selector: ".route-pill" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Route" })).toHaveTextContent(/Auto/);
    const attached = screen.getByRole("list", { name: "Attached documents" });
    expect(within(attached).getByText(/Switchgear rated 480 V/)).toBeInTheDocument();
    expect(within(attached).getByRole("button", { name: "Detach D-A" })).toBeInTheDocument();
    expect(screen.getByText(/Routing is a keyword match, not a model/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(p.onSend).toHaveBeenCalledTimes(1);
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "{Enter}");
    expect(p.onSend).toHaveBeenCalledTimes(2);
  });

  it("says what blocks sending and keeps the button disabled", async () => {
    const p = composer({ blocked: "Attach at least one document from this package." });
    expect(screen.getByRole("button", { name: /Send/ })).toBeDisabled();
    expect(screen.getByText("Attach at least one document from this package.")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "{Enter}");
    expect(p.onSend).not.toHaveBeenCalled();
  });

  it("attaches only documents the API lists, and closes the picker on Escape", async () => {
    const p = composer();
    // Radix opens its menu on a primary-button pointerdown
    fireEvent.pointerDown(screen.getByRole("button", { name: /Attach from this package/ }), { button: 0, ctrlKey: false, pointerType: "mouse" });
    const picker = await screen.findByRole("menu");
    expect(within(picker).getByRole("menuitemcheckbox", { name: /D-A/ })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(within(picker).getByRole("menuitemcheckbox", { name: /D-SYN-TABLE60/ }));
    expect(p.onToggleDocument).toHaveBeenCalledWith("D-SYN-TABLE60");
    expect(within(picker).getByText(/no upload/)).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("uploads dropped and pasted files like picked ones", () => {
    const onUploadFiles = vi.fn();
    composer({ onUploadFiles });
    const file = new File(["x"], "plate.png", { type: "image/png" });
    fireEvent.drop(screen.getByRole("textbox", { name: "Ask the specialists" }), { dataTransfer: { types: ["Files"], files: [file] } });
    fireEvent.paste(screen.getByRole("textbox", { name: "Ask the specialists" }), { clipboardData: { items: [{ kind: "file", getAsFile: () => file }] } });
    expect(onUploadFiles.mock.calls).toEqual([[[file]], [[file]]]);
  });

  it("uploads dropped schedule files, which browsers give an XML type or none", () => {
    const onUploadFiles = vi.fn();
    composer({ onUploadFiles });
    const files = [
      new File(["x"], "Plan.XML", { type: "text/xml" }),
      new File(["x"], "plan.xer", { type: "" }),
    ];
    fireEvent.drop(screen.getByRole("textbox", { name: "Ask the specialists" }), { dataTransfer: { types: ["Files"], files } });
    expect(onUploadFiles.mock.calls).toEqual([[files]]);
  });

  it("cannot send while an upload is in progress", async () => {
    const p = composer({ onUploadFiles: vi.fn(), uploading: true });
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    await userEvent.type(screen.getByRole("textbox", { name: "Ask the specialists" }), "{Enter}");
    expect(p.onSend).not.toHaveBeenCalled();
  });

  it("disables attaching when the API serves no document list and says why", () => {
    composer({ documents: null, documentsNote: "This API serves no document list", attached: [] });
    expect(screen.getByRole("button", { name: /Attach from this package/ })).toBeDisabled();
  });
});

describe("WorkLog", () => {
  it("groups the recorded events by plan node, with counts, and links each row to the trace", () => {
    const evs = events("gated_handoff");
    const state = stateOf("gated_handoff");
    const blocks = nodeBlocks(evs, state);
    expect(blocks.length).toBe(Object.keys(state.nodes).length);
    const first = blocks[0]!;
    expect(first.counts.tools).toBe(evs.filter((e) => e.node_id === first.nodeId && e.kind === "tool.call").length);

    render(<WorkLog runId={state.run_id} events={evs} state={state} />);
    const log = screen.getByRole("list", { name: "Specialist work" });
    for (const t of within(log).queryAllByRole("button", { expanded: false })) fireEvent.click(t);
    const rows = log.querySelectorAll(".wl-row");
    expect(rows.length).toBeGreaterThan(0);
    for (const a of log.querySelectorAll(".wl-row a")) expect(a.getAttribute("href")).toMatch(/\/trace\?step=\d+$/);
  });

  it("collapses a node on the handler's own toggle", async () => {
    const state = stateOf("gated_handoff");
    render(<WorkLog runId={state.run_id} events={events("gated_handoff")} state={state} />);
    const head = screen.getAllByRole("button", { expanded: true })[0]!;
    await userEvent.click(head);
    expect(head).toHaveAttribute("aria-expanded", "false");
  });
});

describe("Gates", () => {
  it("posts approve_handoff or deny_handoff and shows only what the coordinator answered", async () => {
    const onVerdict = vi.fn().mockResolvedValue({ state: "rejected", reason: "handoff H-1 is already denied" });
    render(<Gates gates={[{ handoffId: "H-1", question: "bid_leveling asks lead_time", verdict: null }]} onVerdict={onVerdict} />);
    expect(screen.getByText(/^Bid leveling wants to bring in /)).toBeInTheDocument();
    expect(screen.getByText("waiting for you")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Release" }));
    expect(onVerdict).toHaveBeenCalledWith("H-1", "approve_handoff");
    expect(await screen.findByText("Not recorded: handoff H-1 is already denied")).toBeInTheDocument();
  });

  it("offers to continue the run only once every gate is decided", async () => {
    const onContinue = vi.fn();
    const { rerender } = render(
      <Gates gates={[{ handoffId: "H-1", question: "q", verdict: "released" }, { handoffId: "H-2", question: "q", verdict: null }]}
        onVerdict={vi.fn()} onContinue={onContinue} requestId="REQ-1" />,
    );
    expect(screen.queryByRole("button", { name: "Continue the run" })).toBeNull();
    expect(screen.getByText("Handoff released")).toBeInTheDocument();
    rerender(
      <Gates gates={[{ handoffId: "H-1", question: "q", verdict: "released" }, { handoffId: "H-2", question: "q", verdict: "denied" }]}
        onVerdict={vi.fn()} onContinue={onContinue} requestId="REQ-1" />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Continue the run" }));
    expect(onContinue).toHaveBeenCalled();
    expect(screen.getByText("REQ-1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Release" })).toBeNull();
  });
});

describe("ItemContext", () => {
  it("shows the finding an item is about with its confidence and a link to the cited page", () => {
    const env = reviewEnvelope();
    const f = env.findings.find((x) => x.evidence_ids.length > 0)!;
    render(<ItemContext runId="RUN-1" findingIds={[f.finding_id, "F-MISSING"]} envelopes={[env]} />);
    expect(screen.getByText(f.statement)).toBeInTheDocument();
    expect(screen.getAllByRole("link").some((a) => a.getAttribute("href")?.startsWith("/evidence/"))).toBe(true);
    expect(screen.getByText(/its stored result is not readable/)).toBeInTheDocument();
  });
});

describe("Timed handoffs and parent-child activity tree", () => {
  const mkEvent = (over: Partial<RunEvent>): RunEvent => ({
    event_id: "EV-1",
    seq: 1,
    run_id: "RUN-1",
    request_id: "REQ-1",
    correlation_id: "COR-1",
    parent_run_id: null,
    parent_span_id: null,
    span_id: "SP-1",
    specialist: null,
    step_id: null,
    node_id: null,
    edge_id: null,
    ts: "2026-12-08T12:00:00Z",
    kind: "handoff.requested",
    payload: {},
    payload_hash: "a".repeat(64),
    actor: "system",
    scope_id: "PRJ-DEMO",
    ...over,
  });

  it("shows timed 5s countdown banner inside AgentActivity (auto-opened while counting) and commits operator Approve/Deny", async () => {
    const deadline = new Date(Date.now() + 4500).toISOString();
    const onGateVerdict = vi.fn().mockResolvedValue({ state: "applied", reason: null });
    const reqEvent = mkEvent({
      seq: 1,
      run_id: "RUN-1",
      node_id: "N-1",
      specialist: "bid_leveling",
      edge_id: "E-1",
      payload: {
        handoff_id: "H-TIMED-1",
        target_specialist: "lead_time_prediction",
        source_specialist: "bid_leveling",
        tool: "lead_time.read_value",
        reason_code: "BL-HO-2",
        mode: "same_run",
        review_seconds: 5,
        deadline_at: deadline,
      },
    });
    const { rerender } = render(
      <AgentActivity
        inFlight
        runs={[{ runId: "RUN-1", specialist: "bid_leveling" }]}
        streams={{ RUN_1: undefined } as never}
        verdicts={{}}
        onGateVerdict={onGateVerdict}
        statusText="Checking"
      />,
    );
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();

    rerender(
      <AgentActivity
        inFlight
        runs={[{ runId: "RUN-1", specialist: "bid_leveling" }]}
        streams={{ "RUN-1": { events: [reqEvent], lastSeq: 1, connection: "open", finished: false } }}
        verdicts={{}}
        onGateVerdict={onGateVerdict}
        statusText="Waiting for handoff"
      />,
    );
    expect(screen.getByText(/Auto-approving in \d+s unless you deny it/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Deny" }));
    expect(onGateVerdict).toHaveBeenCalledWith("H-TIMED-1", "deny_handoff", "RUN-1");

    // Reconnect/refresh with recorded automatic release keeps resolved state and hides pending buttons
    const autoSched = mkEvent({
      seq: 2,
      run_id: "RUN-1",
      node_id: "N-1",
      edge_id: "E-1",
      kind: "handoff.scheduled",
      payload: {
        handoff_id: "H-TIMED-1",
        target_specialist: "lead_time_prediction",
        tool: "lead_time.read_value",
        reason_code: "BL-HO-2",
        mode: "same_run",
        decision_source: "automatic",
      },
    });
    rerender(
      <AgentActivity
        inFlight={false}
        runs={[{ runId: "RUN-1", specialist: "bid_leveling" }]}
        streams={{ "RUN-1": { events: [reqEvent, autoSched], lastSeq: 2, connection: "closed", finished: true } }}
        verdicts={{}}
        onGateVerdict={onGateVerdict}
      />,
    );
    expect(screen.getByText("Automatically approved after 5s review window.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Deny" })).toBeNull();
  });

  it("nests parent-child runs by stable parentRunId and shows denied branches in WorkLog", () => {
    render(
      <AgentActivity
        inFlight={false}
        runs={[
          { runId: "RUN-PARENT", specialist: "spec_submittal_compliance" },
          { runId: "RUN-CHILD", specialist: "product_discovery", parentRunId: "RUN-PARENT", parentNodeId: "N-1" },
        ]}
      />,
    );
    const tree = screen.getByRole("list", { name: "Amber tool activity" });
    const nested = within(tree).getByRole("list", { name: "Nested agent calls" });
    expect(within(nested).getByText("Product discovery")).toBeInTheDocument();

    const baseState = stateOf("gated_handoff");
    const evs = events("gated_handoff");
    const rootNodeId = Object.keys(baseState.nodes)[0]!;
    const deniedEv: RunEvent = {
      ...evs[0]!,
      seq: 999,
      node_id: rootNodeId,
      kind: "handoff.denied",
      payload: { target_specialist: "vendor_discovery", tool: "vendor_discovery.find_vendors", decision_source: "operator" },
    };
    render(<WorkLog runId={baseState.run_id} events={[...evs, deniedEv]} state={baseState} />);
    expect(screen.getAllByText(/Denied/).length).toBeGreaterThan(0);
  });
});
