import { fireEvent, render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import type { Envelope, RunEvent } from "@/contract";
import { initialState } from "@/lib/reducer";
import { CompliancePanel } from "./Panel";
import { selectCompliancePanel } from "./selectors";

vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: {} },
  Document: ({ children }: { children: ReactNode }) => <div data-testid="doc">{children}</div>,
  Page: ({ onLoadSuccess }: { onLoadSuccess?: (p: { originalWidth: number }) => void }) => {
    onLoadSuccess?.({ originalWidth: 612 });
    return <canvas data-testid="canvas" />;
  },
}));
vi.mock("react-pdf/dist/Page/TextLayer.css", () => ({}));

function makeComplianceEnvelope(): Envelope {
  return {
    as_of: "2026-11-28",
    assumptions: [],
    checks_run: [
      {
        check_id: "SC-J1-COVERAGE",
        result: "pass",
        location: "spec_part2",
        message: "Part 2 articles 2.1, 2.3 visited; 2.4 skipped (not applicable)",
      },
    ],
    correlation_id: "COR-1",
    created_at: "2026-11-28T12:00:00Z",
    depends_on: [],
    errors: [],
    evidence: [
      {
        evidence_id: "E-REQ-1",
        tier: "document_text",
        side: "requirement",
        document_id: "DOC-SPEC",
        document_version_hash: "sha-spec",
        content_hash: "c-spec-1",
        quote: "2.1.A Emergency Standby rating ISO 8528 ESP >= 2000 kW at 40 C.",
        verified: true,
        locator: { page: 3, bbox: [40, 120, 400, 138] },
        verifier_log: { V1: "pass: quote found", V2: "pass: exact", V3: "pass: 2000", V4: "pass: kW" },
      },
      {
        evidence_id: "E-OFF-1",
        tier: "document_table",
        side: "claim",
        document_id: "DOC-SUB",
        document_version_hash: "sha-sub",
        content_hash: "c-sub-1",
        quote: "Model SYN-2000 Standby output 1850 kW (PRP 1700 kW) at 40 C.",
        verified: true,
        locator: { page: 2, bbox: [50, 210, 420, 226] },
        verifier_log: { V1: "pass: quote found", V2: "pass: exact", V3: "pass: 1850", V4: "pass: kW" },
      },
    ],
    findings: [
      {
        finding_id: "F-REQ-SAF",
        type: "requirement_record",
        subject_key: "SK-REQ-SAF",
        severity: "info",
        statement: "Standby output >= 2000 kW",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: ["E-REQ-1"],
        payload: {
          requirement_id: "REQ-01",
          requirement_set_id: "RS-1",
          section: "26 32 15",
          article: "2.1 Generator Rating",
          parameter: "standby_kw",
          safety_class: true,
          must_check: true,
          obligation: "required",
          operator: "ge",
          unit: "kW",
          value: 2000,
          source_kind: "spec_part2",
          status: "active",
          addendum_ref: "ADD-02",
        },
      },
      {
        finding_id: "F-REQ-NON",
        type: "requirement_record",
        subject_key: "SK-REQ-NON",
        severity: "info",
        statement: "Enclosure finish",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          requirement_id: "REQ-02",
          requirement_set_id: "RS-1",
          section: "26 32 15",
          article: "2.3 Enclosure",
          parameter: "paint_color",
          safety_class: false,
          must_check: false,
          obligation: "preferred",
          operator: "eq",
          unit: null,
          value: "RAL 7035",
          source_kind: "spec_part2",
          status: "active",
        },
      },
      {
        finding_id: "F-VER-1",
        type: "verdict_deviation_undisclosed",
        subject_key: "SK-VER-1",
        severity: "blocking",
        statement: "Offered 1850 kW is 150 kW below required 2000 kW and undisclosed on transmittal",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: ["E-REQ-1", "E-OFF-1"],
        freshness: "fresh",
        dispute_state: "none",
        payload: {
          pair_key: "REQ-01::ITEM-A",
          requirement_id: "REQ-01",
          requirement_set_id: "RS-1",
          offered_key: "ITEM-A",
          offered_item_id: "SYN-2000",
          product_id: "PROD-SYN-2000",
          parameter: "standby_kw",
          operator: "ge",
          verdict: "deviation_undisclosed",
          margin: -150,
          required_unit: "kW",
          required_value: 2000,
          offered_value: 1850,
          offered_unit: "kW",
          required_condition: { rating_class: "ISO_ESP", ambient_c: 40 },
          offered_condition: { rating_class: "ISO_ESP", ambient_c: 40 },
          computation_id: "CMP-SC-01",
          evidence_rank: 1,
          reason: "Undisclosed shortfall (-150 kW) on safety-class standby rating.",
          safety_class: true,
          must_check: true,
          value_unverified: false,
        },
      },
      {
        finding_id: "F-SUM-1",
        type: "submittal_summary",
        subject_key: "SK-SUM-1",
        severity: "blocking",
        statement: "1 undisclosed deviation",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          result_id: "RES-SC-1",
          submittal_id: "SUB-01",
          submittal_revision: "rev-2",
          review_due_date: "2026-12-10",
          long_lead: true,
          open_blocking: 1,
          open_review: 0,
          requirements_checked: 1,
          requirements_unchecked: 1,
          by_verdict: { compliant: 0, deviation_undisclosed: 1 },
        },
      },
    ],
    handoff_requests: [],
    model_runtime: null,
    open_items: [
      {
        open_item_id: "OI-Q-DEV-UND",
        reason_code: "DEVIATION_UNDISCLOSED",
        owner_role: "design_professional",
        from_role: "spec_submittal_compliance",
        blocking: true,
        deadline: "2026-12-05",
        question: "Confirm whether undisclosed 1850 kW standby shortfall requires R&R.",
        needed: "disposition_choice",
        answer_schema: { type: "object", properties: { disposition: { type: "string" } } },
        finding_ids: ["F-VER-1"],
      },
      {
        open_item_id: "OI-UNCHK",
        reason_code: "REQUIREMENT_UNCHECKED",
        owner_role: "operator",
        from_role: "spec_submittal_compliance",
        blocking: false,
        deadline: null,
        question: "Check REQ-02 enclosure paint color.",
        needed: "paint_verification",
        answer_schema: { type: "object", properties: { checked: { type: "boolean" } } },
        finding_ids: [],
      },
    ],
    request_id: "REQ-RUN-1",
    result_id: "RES-SC-1",
    review: { reviewer_role: "design_professional", status: "REQUIRED", reason_codes: ["UNDISCLOSED_DEVIATION"] },
    run: {
      run_id: "RUN-SC-1",
      mode: "pipeline",
      prompt_version: "1.0.0",
      rule_pack_version: "1.0.0",
      profile_hash: "prof-1",
      duration_ms: 420,
      cost_estimate: 0,
      budget_used: { tools: 2, tokens: 0 },
      capability_downgrade: false,
      egress_log_ref: null,
      reviewer_same_family: false,
      weights_sha256: null,
    },
    schema_version: "1.0.0",
    specialist: { id: "spec_submittal_compliance", version: "1.0.0" },
    status: "needs_human",
    summary: "Submittal has 1 undisclosed safety deviation",
    valid_until: null,
  };
}

function evBase(seq: number, kind: string, payload: Record<string, unknown>): RunEvent {
  return {
    seq,
    event_id: `EV-${seq}`,
    run_id: "RUN-SC-1",
    request_id: "REQ-RUN-1",
    correlation_id: "COR-1",
    scope_id: "SCOPE-1",
    node_id: "N-SC",
    edge_id: null,
    parent_run_id: null,
    parent_span_id: null,
    span_id: `SP-${seq}`,
    step_id: `ST-${seq}`,
    specialist: "spec_submittal_compliance",
    ts: `2026-11-28T12:00:0${seq}Z`,
    actor: "spec_submittal_compliance",
    kind,
    payload,
    payload_hash: `ph-${seq}`,
  };
}

function makeEvents(): RunEvent[] {
  return [
    evBase(1, "gate.fired", {
      rule_id: "SC-3",
      effect: "blocked",
      finding_ids: ["F-VER-1"],
      requirement_id: "REQ-01",
    }),
    evBase(2, "finding.stale", {
      finding_id: "F-VER-1",
      freshness_from: "fresh",
      freshness_to: "stale",
      via: ["D-REV-2"],
      cause: { kind: "document", ref: "D-REV-2", version_hash: "h2" },
    }),
    evBase(3, "finding.recomputed", {
      finding_id: "F-VER-1",
      early_cutoff: true,
      output_hash_before: "h1",
      output_hash_after: "h1",
    }),
  ];
}

describe("CompliancePanel", () => {
  it("pins safety_class requirements first and maps cells and coverage", () => {
    const env = makeComplianceEnvelope();
    const state = initialState("RUN-SC-1");
    const model = selectCompliancePanel(env, makeEvents(), state);

    expect(model.requirements.map((r) => r.requirementId)).toEqual(["REQ-01", "REQ-02"]);
    expect(model.requirements[0]!.safetyClass).toBe(true);
    expect(model.gates[0]!.ruleId).toBe("SC-3");
    expect(model.coverage.uncheckedItems).toHaveLength(1);
    expect(model.addendaDiffs.some((d) => d.addendumRef === "ADD-02")).toBe(true);
  });

  it("opens CellDrawer with side-by-side quotes, V1-V4 checks, and PDF bbox links on cell click", () => {
    const env = makeComplianceEnvelope();
    const state = initialState("RUN-SC-1");
    render(
      <CompliancePanel
        envelope={env}
        events={makeEvents()}
        state={state}
        evidenceHref={(evId, fid) => `/evidence/DOC/1?evidence=${evId}&finding=${fid ?? ""}`}
      />,
    );

    const cell = screen.getByTestId("cell-REQ-01-ITEM-A");
    expect(cell).toHaveTextContent("undisclosed dev. (-150 kW)");
    fireEvent.click(cell);

    const drawer = screen.getByTestId("cell-drawer");
    expect(within(drawer).getByText(/Emergency Standby rating ISO 8528 ESP/)).toBeInTheDocument();
    expect(within(drawer).getByText(/Model SYN-2000 Standby output 1850 kW/)).toBeInTheDocument();
    expect(within(drawer).getAllByText("kW")).toHaveLength(2) // V4 note, one per citation (verdict is a separate chip);
    expect(within(drawer).getByText(/recomputed \(early cutoff\)/)).toBeInTheDocument();
    expect(within(drawer).getByTestId("bbox-E-REQ-1")).toHaveAttribute("data-active", "true");
    expect(within(drawer).getByTestId("bbox-E-OFF-1")).toHaveAttribute("data-active", "true");

    const links = within(drawer).getAllByRole("link", { name: /Open PDF bbox/ });
    expect(links).toHaveLength(2);
    expect(links[0]).toHaveAttribute("href", "/evidence/DOC/1?evidence=E-REQ-1&finding=F-VER-1");
    expect(links[1]).toHaveAttribute("href", "/evidence/DOC/1?evidence=E-OFF-1&finding=F-VER-1");
  });

  it("clears checking chip on all-compliant reqs, renders blocked gate & fail coverage tones, and keeps stale after recompute", () => {
    const env = makeComplianceEnvelope();
    env.checks_run = [
      { check_id: "SC-J1-COVERAGE", result: "fail", location: "spec_part2", message: "Part 2 skipped" },
    ];
    env.findings = env.findings.map((f) =>
      f.finding_id === "F-VER-1"
        ? {
            ...f,
            type: "verdict_compliant",
            severity: "info",
            payload: { ...(f.payload as Record<string, unknown>), verdict: "compliant", margin: 50 },
          }
        : f,
    );
    const events: RunEvent[] = [
      evBase(1, "verifier.result", { requirement_id: "REQ-01" }),
      evBase(2, "gate.fired", { rule_id: "SC-3", effect: "blocked", finding_ids: ["F-VER-1"], requirement_id: "REQ-01" }),
      evBase(3, "finding.stale", { finding_id: "F-VER-1", freshness_from: "fresh", freshness_to: "stale", via: [], cause: { kind: "document", ref: "D-2", version_hash: "h2" } }),
      evBase(4, "finding.recomputed", { finding_id: "F-VER-1", early_cutoff: false, output_hash_before: "h1", output_hash_after: "h2" }),
      evBase(5, "finding.stale", { finding_id: "F-VER-1", freshness_from: "fresh", freshness_to: "stale", via: [], cause: { kind: "document", ref: "D-3", version_hash: "h3" } }),
    ];
    const model = selectCompliancePanel(env, events, initialState("RUN-SC-1"));
    expect(model.checkingRequirementIds).toEqual([]);

    render(<CompliancePanel envelope={env} events={events} state={initialState("RUN-SC-1")} evidenceHref={() => null} />);
    expect(screen.queryByText(/checking .* req/)).not.toBeInTheDocument();
    expect(screen.getByText("SC-J1: fail").closest("[data-tone]")).toHaveAttribute("data-tone", "bad");
    expect(screen.getByText("SC-3").closest("[data-status]")).toHaveAttribute("data-status", "blocking");
    expect(screen.getByTestId("cell-REQ-01-ITEM-A")).toHaveTextContent("· stale");
    expect(screen.getByTestId("cell-REQ-01-ITEM-A")).not.toHaveTextContent("· recomputed");
  });

  it("renders stale status when state.stale includes the verdict finding id", () => {
    const env = makeComplianceEnvelope();
    const state = { ...initialState("RUN-SC-1"), stale: ["F-VER-1"] };
    render(
      <CompliancePanel
        envelope={env}
        events={makeEvents()}
        state={state}
        evidenceHref={() => "/evidence/D/1"}
      />,
    );
    const cell = screen.getByTestId("cell-REQ-01-ITEM-A");
    expect(cell.querySelector('[data-status="stale"]')).not.toBeNull();
  });

  it("matches structural snapshot over compliance fixture", () => {
    const { container } = render(
      <CompliancePanel
        envelope={makeComplianceEnvelope()}
        events={makeEvents()}
        state={initialState("RUN-SC-1")}
        evidenceHref={(eid, fid) => `/evidence/DOC/1?evidence=${eid}&finding=${fid ?? ""}`}
      />,
    );
    expect(container.firstChild).toMatchSnapshot();
  });
});
