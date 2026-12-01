import { fireEvent, render, screen, within } from "@testing-library/react";
import { reviewEnvelope } from "@/test/fixtures";
import { CompareView } from "./CompareView";
import { ComplianceMatrix } from "./ComplianceMatrix";
import { DeliveryBands } from "./DeliveryBands";
import { LevelingGrid } from "./LevelingGrid";
import { Scorecard, type ScorecardRow } from "./Scorecard";

describe("LevelingGrid", () => {
  const props = {
    bidders: [{ id: "B1", label: "SYN-Bidder A" }, { id: "B2", label: "SYN-Bidder B" }],
    rows: [
      { line_id: "L2", label: "Switchgear", cells: { B1: { display: "120", basis: "stated" as const, href: "/evidence/D/1?x" }, B2: { display: "", basis: "unpriced" as const } } },
      { line_id: "L1", label: "Cable", cells: { B1: { display: "90", basis: "estimated" as const } } },
    ],
  };
  it("shows each recorded cell with its basis and links it to evidence", () => {
    render(<LevelingGrid {...props} />);
    expect(screen.getByRole("link", { name: /120/ })).toHaveAttribute("href", "/evidence/D/1?x");
    expect(screen.getAllByTitle("unpriced")).toHaveLength(1);
    expect(screen.getByText("not in bid")).toBeInTheDocument();
  });
  it("sorts by a column", () => {
    render(<LevelingGrid {...props} />);
    const before = screen.getAllByRole("row").slice(1, 3).map((r) => within(r).getAllByRole("cell")[0]!.textContent);
    expect(before).toEqual(["L2", "L1"]);
    fireEvent.click(screen.getByRole("button", { name: /Line/ }));
    const after = screen.getAllByRole("row").slice(1, 3).map((r) => within(r).getAllByRole("cell")[0]!.textContent);
    expect(after).toEqual(["L1", "L2"]);
  });
});

describe("DeliveryBands", () => {
  it("draws a band per item and the need-by tick", () => {
    render(<DeliveryBands rows={[
      { id: "I1", label: "SYN-Switchgear", p50: "2027-03-01", p80: "2027-04-15", need_by: "2027-03-20", href: "/evidence/D/2" },
      { id: "I2", label: "SYN-Generator", p50: "", p80: "", withheld: "dates withheld: start unknown" },
    ]} />);
    expect(screen.getByTestId("band-I1").querySelector("rect")).not.toBeNull();
    expect(screen.getByLabelText("need-by 2027-03-20")).toBeInTheDocument();
    expect(screen.getByText("dates withheld: start unknown")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "SYN-Switchgear" })).toHaveAttribute("href", "/evidence/D/2");
  });
});

describe("ComplianceMatrix", () => {
  it("shows the recorded status per requirement and submittal", () => {
    render(<ComplianceMatrix
      requirements={[{ id: "R-1", label: "480 V rating" }, { id: "R-2", label: "NEMA 3R" }]}
      columns={[{ id: "S1", label: "Submittal 1" }]}
      cells={{ "R-1": { S1: { status: "complete", label: "met", href: "/evidence/D/1" } } }} />);
    expect(within(screen.getByTestId("cell-R-1-S1")).getByText("met")).toBeInTheDocument();
    expect(screen.getByText("not assessed")).toBeInTheDocument();
  });
});

describe("CompareView", () => {
  it("aligns findings by subject_key and lists run facts", () => {
    const base = reviewEnvelope();
    const a = { ...base, run: { ...base.run, mode: "agentic" as const } };
    const b = { ...base, result_id: "R-B", findings: base.findings.slice(0, 1), run: { ...base.run, mode: "pipeline" as const } };
    render(<CompareView left={a} right={b} />);
    expect(screen.getByText("pipeline")).toBeInTheDocument();
    const second = screen.getByTestId(`cmp-${a.findings[1]!.subject_key}`);
    expect(within(second).getByText("no finding")).toBeInTheDocument();
  });
});

describe("Scorecard", () => {
  const ci = { k: 9, n: 10, rate: 0.9, ci_low: 0.6, ci_high: 0.98 };
  const row: ScorecardRow = {
    specialist: "reviewer_challenger", split: "dev", ablation: null, mode: "pipeline", eval_run_id: "EV-1",
    n_cases: 10, repeats: 3, dangerous_errors: 0, unsupported_claims: 1, claims_total: 40,
    pass_hat_k: ci, field_accuracy: ci, field_accuracy_cluster_ci: { point: 0.9, lo: 0.7, hi: 0.97 },
    omitted_fields: 1, hallucinated_fields: 0, abstained_runs: 2, failed_runs: 0, run_ms_p50: 120, run_ms_p95: 400,
  };
  it("shows headlines first and the intervals as computed", () => {
    render(<Scorecard rows={[row]} />);
    const headings = screen.getAllByRole("heading").map((h) => h.textContent);
    expect(headings).toEqual(["Headlines", "Outcomes"]);
    expect(screen.getByText("1 / 40")).toBeInTheDocument();
    expect(screen.getAllByText("9/10 = 90%")).toHaveLength(2);
    expect(screen.getAllByText("[60%, 98%]")).toHaveLength(2);
  });
});
