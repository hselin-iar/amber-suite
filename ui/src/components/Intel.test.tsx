import { fireEvent, render, screen } from "@testing-library/react";
import type { Confidence } from "@/contract";
import { findingRowsOf } from "@/lib/run-data";
import { reviewEnvelope, stateOf } from "@/test/fixtures";
import { FindingBoard } from "./FindingBoard";

/** Findings sit behind their category card: open every category. */
const openGroups = () => document.querySelectorAll<HTMLElement>(".fgroups button[aria-expanded='false']").forEach((b) => fireEvent.click(b));
import { ConfidenceGauge, PipelineStrip, SitRep, SpecialistMark } from "./Intel";

const conf = (over: Partial<Confidence> = {}): Confidence =>
  ({ band: "high", calibration: "uncalibrated", interval: null, kind: "extraction", method: "toy.code", value: null, ...over }) as Confidence;

describe("SitRep", () => {
  it("shows each reading with a word, and a status as icon plus word", () => {
    const { container } = render(
      <SitRep
        label="Run situation"
        cells={[
          { id: "a", label: "Needs you", value: 3, unit: "open", status: "needs_human" },
          { id: "b", label: "Running", value: 0, sub: "nothing running" },
        ]}
      />,
    );
    expect(screen.getByRole("region", { name: "Run situation" })).toBeInTheDocument();
    expect(screen.getByText("Needs you", { selector: ".sit-label" })).toBeInTheDocument();
    expect(screen.getByText("needs you", { selector: ".sit-status" })).toBeInTheDocument();
    expect(container.querySelector(".sit-status svg")).not.toBeNull();
    expect(screen.getByText("nothing running")).toBeInTheDocument();
  });
  it("makes a linked cell a link", () => {
    render(<SitRep label="x" cells={[{ id: "a", label: "Needs you", value: 1, href: "/needs-you" }]} />);
    expect(screen.getByRole("link")).toHaveAttribute("href", "/needs-you");
  });
});

describe("ConfidenceGauge", () => {
  it("states band and calibration in words, never colour alone", () => {
    render(<ConfidenceGauge confidence={conf({ band: "medium" })} />);
    expect(screen.getByRole("img", { name: /confidence medium, uncalibrated, extraction/ })).toBeInTheDocument();
    expect(screen.getByText("uncalibrated")).toBeInTheDocument();
  });
  it("shows the recorded value of a measured confidence and no uncalibrated flag", () => {
    const { container } = render(<ConfidenceGauge confidence={conf({ band: "high", calibration: "measured", value: 0.91 })} />);
    expect(screen.getByText("0.91")).toBeInTheDocument();
    expect(screen.queryByText("uncalibrated")).toBeNull();
    expect(container.querySelectorAll('.gauge-ticks i[data-on="true"]')).toHaveLength(3);
  });
});

describe("SpecialistMark and PipelineStrip", () => {
  it("names the specialist and keeps its paint", () => {
    const { container } = render(<SpecialistMark id="bid_leveling" tool="bid_leveling.level_bids" />);
    expect(screen.getByText("Bid leveling")).toBeInTheDocument();
    expect(screen.getByText("level_bids")).toBeInTheDocument();
    expect(container.querySelector("[data-paint]")).not.toBeNull();
  });
  it("lists the recorded plan nodes in order with a status word each", () => {
    const state = stateOf("gated_handoff");
    render(<PipelineStrip state={state} />);
    const list = screen.getByRole("list", { name: /Plan nodes/ });
    expect(list.querySelectorAll("li").length).toBe(Object.keys(state.nodes).length);
  });
});

describe("FindingBoard", () => {
  it("lists findings with confidence, severity and a source link one click from the page", () => {
    const env = reviewEnvelope();
    const rows = findingRowsOf([env], []);
    render(<FindingBoard rows={rows} unread={[]} stale={[]} verifier={{}} />);
    openGroups();
    const f = rows[0]!.finding;
    const card = screen.getByTestId(`finding-${f.finding_id}`);
    expect(card).toHaveTextContent(f.statement);
    const link = card.querySelector("a[aria-label^='Open evidence']");
    expect(link?.getAttribute("href")).toMatch(/^\/evidence\//);
    expect(card.querySelector(".gauge")).not.toBeNull();
  });
  it("says so when an announced finding's stored result is unreadable", () => {
    render(<FindingBoard rows={[]} unread={[{ findingId: "F-X", resultId: "R-X", reason: "404" }]} stale={[]} verifier={{}} />);
    expect(screen.getByText(/is not readable from the API/)).toBeInTheDocument();
  });
  it("shows the verifier outcome and marks a stale finding", () => {
    const env = reviewEnvelope();
    const rows = findingRowsOf([env], []);
    const id = rows[0]!.finding.finding_id;
    render(<FindingBoard rows={rows} unread={[]} stale={[id]} verifier={{ [id]: { V1: "pass", V2: "fail", V3: "skip" } }} />);
    openGroups();
    expect(screen.getByRole("img", { name: /Verifier: V1 pass, V2 fail, V3 skip/ })).toBeInTheDocument();
    expect(screen.getAllByText("stale").length).toBeGreaterThan(0);
  });
});
