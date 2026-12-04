/**
 * Reviewer challenges panel over the recorded reviewer envelopes (fixtures/reviewer/console, written
 * by tests/e2e/console_fixtures.py from the real reviewer replaying its recorded model replies).
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Envelope, RunEvent } from "@/contract";
import { fold } from "@/lib/reducer";
import type { PanelProps } from "@/panels/types";
import { ReviewerPanel } from "./ReviewerPanel";

vi.mock("./reviewer.css", () => ({}));

const ROOT = join(__dirname, "..", "..", "..", "..", "fixtures", "reviewer", "console");
const read = <T,>(name: string): T => JSON.parse(readFileSync(join(ROOT, name), "utf8")) as T;
const envelope = (name: string) => read<Envelope>(`${name}.envelope.json`);
const run = read<{ events: RunEvent[] }>("review_run.json");

function props(env: Envelope, extra: Partial<PanelProps> = {}): PanelProps {
  return {
    envelope: env,
    events: [],
    state: fold([]),
    evidenceHref: (id) => `/evidence/D/1?evidence=${id}`,
    runEnvelopes: [env],
    ...extra,
  };
}

describe("ReviewerPanel", () => {
  // jsdom lays nothing out; give the list's scroll box a size so the virtualizer renders rows.
  beforeEach(() => {
    vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(480);
    vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(960);
  });
  afterEach(() => vi.restoreAllMocks());

  it("lists a challenge with its target's dispute state and opens why it was challenged", () => {
    const reviewer = envelope("review_run.reviewer");
    const producer = envelope("review_run.producer");
    render(<ReviewerPanel {...props(reviewer, { events: run.events, state: fold(run.events), runEnvelopes: [producer, reviewer] })} />);
    const [finding] = reviewer.findings;
    const row = screen.getByTestId(`rv-row-${finding!.finding_id}`);
    expect(within(row).getByText("Source mismatch")).toBeInTheDocument();
    expect(within(row).getByText("Disputed")).toBeInTheDocument();
    expect(within(row).getByText("blocking")).toBeInTheDocument();

    fireEvent.click(within(row).getByRole("button", { name: /Source mismatch/ }));
    const drawer = screen.getByTestId("rv-drawer");
    const target = producer.findings[0]!;
    expect(within(drawer).getByText(target.statement)).toBeInTheDocument();
    expect(within(drawer).getByRole("link", { name: "Open the producer finding" }).getAttribute("href")).toMatch(
      new RegExp(`^/evidence/.+result=${producer.result_id}`),
    );
    const answers = within(drawer).getByRole("table", { name: "Rubric answers" });
    expect(within(answers).getByText("R-SS-1").closest("tr")).toHaveTextContent("FALSE");
    // the recorded answer, decision and recompute that followed the review
    expect(screen.getByText("Decision recorded")).toBeInTheDocument();
    expect(screen.getByText("Target recomputed")).toBeInTheDocument();
    fireEvent.click(within(drawer).getByRole("button", { name: "Close why challenged" }));
    expect(screen.queryByTestId("rv-drawer")).toBeNull();
  });

  it("says a target was not read when its stored result is not on the page", () => {
    render(<ReviewerPanel {...props(envelope("rf_agentic_mismatch"))} />);
    expect(screen.getByText("Dispute state not read")).toBeInTheDocument();
  });

  it("shows a read target without a recorded dispute_state as not read, not as no dispute", () => {
    const reviewer = envelope("review_run.reviewer");
    const producer = envelope("review_run.producer");
    const bare = { ...producer, findings: producer.findings.map((f) => ({ ...f, dispute_state: undefined })) };
    render(<ReviewerPanel {...props(reviewer, { runEnvelopes: [bare, reviewer] })} />);
    const row = screen.getByTestId(`rv-row-${reviewer.findings[0]!.finding_id}`);
    expect(within(row).getByText("Dispute state not read")).toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: /Source mismatch/ }));
    expect(within(screen.getByTestId("rv-drawer")).getByText("Dispute state not read")).toBeInTheDocument();
    expect(screen.queryByText("No dispute")).toBeNull();
  });

  it("shows the run badge only when the rows agree, else mixed", () => {
    const a = envelope("rf_agentic_mismatch");
    const f = a.findings[0]!;
    const other = { ...f, finding_id: "F-RVMIXED00000000000000000000", payload: { ...f.payload, heterogeneity: "same_model" } };
    render(<ReviewerPanel {...props({ ...a, findings: [f, other] })} />);
    expect(screen.getByText("Mixed heterogeneity across rows")).toBeInTheDocument();
  });

  it("labels no challenge as such and never as verified", () => {
    const { container } = render(<ReviewerPanel {...props(envelope("rf_agentic_supported"))} />);
    expect(screen.getAllByText("No challenge raised").length).toBeGreaterThan(0);
    expect(container.textContent?.toLowerCase()).not.toContain("verified");
  });

  it("filters the list from the coverage bar", () => {
    const a = envelope("rf_agentic_mismatch");
    const b = envelope("rf_agentic_supported");
    const both = { ...a, findings: [...a.findings, ...b.findings] };
    render(<ReviewerPanel {...props(both)} />);
    const list = () => screen.getAllByTestId(/^rv-row-/).map((r) => r.dataset.type);
    expect(list()).toEqual(["source_mismatch", "no_challenge_raised"]);
    const legend = screen.getByLabelText("Coverage");
    fireEvent.click(within(legend).getByRole("button", { name: /No challenge raised/ }));
    expect(list()).toEqual(["no_challenge_raised"]);
    fireEvent.click(within(legend).getByRole("button", { name: "Show all" }));
    expect(list()).toHaveLength(2);
  });

  it.each([
    ["rf_pipeline_checker_disagrees", "checker", ["Reviewer", "Checker"]],
    ["pw_pipeline_flip", "order", ["Order A then B", "Order B then A"]],
    ["rf_pipeline_trials_disagree", "trials", ["Trial 1", "Trial 2"]],
  ])("shows %s side by side", (name, kind, titles) => {
    const env = envelope(name);
    render(<ReviewerPanel {...props(env)} />);
    const pane = screen.getByTestId(`rv-disagree-${env.findings[0]!.finding_id}`);
    expect(pane.dataset.kind).toBe(kind);
    for (const t of titles) expect(within(pane).getByRole("heading", { name: t })).toBeInTheDocument();
    expect(within(pane).getByRole("link", { name: /^Answer / }).getAttribute("href")).toContain("?item=");
  });

  it("shows no disagreement pane for an inconclusive review that is not a trial split", () => {
    render(<ReviewerPanel {...props(envelope("rf_agentic_budget"))} />);
    expect(screen.queryByLabelText("Disagreements")).toBeNull();
    expect(screen.getAllByText("Review inconclusive").length).toBeGreaterThan(0);
  });

  it("shows the server's health row as written, or says it is not recorded", () => {
    const env = envelope("rf_agentic_mismatch");
    const { unmount } = render(<ReviewerPanel {...props(env)} />);
    expect(within(screen.getByLabelText("Reviewer health")).getByText(/Not recorded on this run/)).toBeInTheDocument();
    unmount();
    const health = { check_id: "RV-HEALTH", location: "run", result: "pass" as const, message: "challenge 1/1, inconclusive 0/1" };
    render(<ReviewerPanel {...props({ ...env, checks_run: [...env.checks_run, health] })} />);
    expect(within(screen.getByLabelText("Reviewer health")).getByText(health.message)).toBeInTheDocument();
  });

  it("names the models behind the heterogeneity badge", () => {
    const reviewer = envelope("review_run.reviewer");
    render(<ReviewerPanel {...props(reviewer, { events: run.events })} />);
    const badge = screen.getByText("Different family").closest(".rv-badge");
    expect(badge?.getAttribute("title")).toMatch(/^Reviewer: .+ · Producer: /);
  });
});
