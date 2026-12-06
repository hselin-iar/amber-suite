import { act, fireEvent, render, screen, within } from "@testing-library/react";
import type { Envelope, RunEvent } from "@/contract";
import { postControl } from "@/lib/api";
import { initialState } from "@/lib/reducer";
import { DrivingPathGraph } from "./DrivingPathGraph";
import { DeliveryRiskPanel } from "./Panel";
import { selectScheduleRiskPanel } from "./selectors";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    postControl: vi.fn(async () => ({
      command_id: "CMD-1",
      command: "answer_open_item",
      state: "applied" as const,
      reason: null,
      detail: {},
    })),
  };
});

function evBase(seq: number, kind: string, payload: Record<string, unknown>): RunEvent {
  return {
    seq,
    event_id: `EV-${seq}`,
    run_id: "RUN-SR-1",
    request_id: "REQ-SR-1",
    correlation_id: "COR-SR-1",
    scope_id: "SCOPE-SR",
    node_id: "N-SR",
    edge_id: null,
    parent_run_id: null,
    parent_span_id: null,
    span_id: `SP-${seq}`,
    step_id: `ST-${seq}`,
    specialist: "schedule_delivery_risk",
    ts: `2026-11-28T12:00:0${seq}Z`,
    actor: "schedule_delivery_risk",
    kind,
    payload,
    payload_hash: `ph-${seq}`,
  };
}

function makeScheduleEnvelope(): Envelope {
  return {
    as_of: "2026-11-28",
    assumptions: [],
    checks_run: [],
    correlation_id: "COR-SR-1",
    created_at: "2026-11-28T12:00:00Z",
    depends_on: [],
    errors: [],
    evidence: [
      {
        evidence_id: "E-SCHED-1",
        tier: "document_table",
        side: "schedule",
        document_id: "DOC-XER-1",
        document_version_hash: "sha-xer-1",
        content_hash: "c-xer-1",
        quote: "ACT-DEL-GEN Deliver 2000kW Generator",
        verified: true,
        locator: { page: 1, bbox: [0, 0, 100, 12], table_id: "TASK", row: 12 },
      },
    ],
    findings: [
      {
        finding_id: "F-HEALTH-1",
        type: "schedule_health",
        subject_key: "SK-HEALTH",
        severity: "review",
        statement: "Schedule restricted: DCMA-01 open ends 8%",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          schedule_version_id: "SCHED-V1",
          data_date: "2026-12-01",
          health_status: "restricted",
          flagged_check_ids: ["DCMA-01"],
          restrict_reasons: ["DCMA-01 open ends > 5%"],
        },
      },
      {
        finding_id: "F-DCMA-01",
        type: "dcma_check",
        subject_key: "SK-DCMA-01",
        severity: "review",
        statement: "Open ends 8% > 5%",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: ["E-SCHED-1"],
        payload: {
          check_id: "DCMA-01",
          metric_value: 0.08,
          threshold: 0.05,
          flagged: true,
          count: 8,
          denominator: 100,
          activity_refs: ["ACT-101", "ACT-102"],
          result: "flag",
        },
      },
      {
        finding_id: "F-CLASS-GEN",
        type: "delivery_risk_class",
        subject_key: "SK-CLASS-GEN",
        severity: "review",
        statement: "GEN-1 is watch (decision by 2026-12-20)",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "medium" },
        evidence_ids: ["E-SCHED-1"],
        payload: {
          item_id: "GEN-1",
          risk_class: "watch",
          decision_date: "2026-12-20",
          rule_ids: ["SR-7"],
        },
      },
      {
        finding_id: "F-CLASS-UPS",
        type: "delivery_risk_class",
        subject_key: "SK-CLASS-UPS",
        severity: "blocking",
        statement: "UPS-1 can_delay_finish (decision by 2026-12-05)",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          item_id: "UPS-1",
          risk_class: "can_delay_finish",
          decision_date: "2026-12-05",
          rule_ids: ["SR-1"],
        },
      },
      {
        finding_id: "F-CHAIN-GEN",
        type: "procurement_chain",
        subject_key: "SK-CHAIN-GEN",
        severity: "info",
        statement: "GEN-1 procurement chain",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          item_id: "GEN-1",
          stages: [
            { stage: "SUBMITTAL_PREP", duration_working_days: 10, source: "assumption" },
            { stage: "FAB", duration_working_days: 90, source: "lead_time", source_ref: "LT-1" },
          ],
        },
      },
      {
        finding_id: "F-FC-GEN",
        type: "forecast_available",
        subject_key: "SK-FC-GEN",
        severity: "review",
        statement: "GEN-1 P80 passes need-by",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "medium" },
        evidence_ids: ["E-SCHED-1"],
        payload: {
          item_id: "GEN-1",
          basis: "lead_time",
          p50_date: "2027-03-01",
          p80_date: "2027-04-20",
          rr_probability: 0.25,
          rr_basis: "historical R&R",
        },
      },
      {
        finding_id: "F-NB-GEN",
        type: "need_by_date",
        subject_key: "SK-NB-GEN",
        severity: "info",
        statement: "GEN-1 need-by 2027-04-01",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          item_id: "GEN-1",
          basis: "set_late_start",
          computation_id: "CMP-NB-1",
          controlling_activity_ref: "ACT-SET-GEN",
          data_date: "2026-12-01",
          need_by_date: "2027-04-01",
          schedule_version_id: "SCHED-V1",
          total_float_working_days: 5,
        },
      },
      {
        finding_id: "F-LINK-GEN",
        type: "item_link",
        subject_key: "SK-LINK-GEN",
        severity: "review",
        statement: "Weak link on GEN-1",
        confidence: { kind: "match", method: "code", calibration: "uncalibrated", band: "low" },
        evidence_ids: [],
        payload: {
          item_id: "GEN-1",
          activity_ref: "ACT-DEL-GEN",
          chain_stage: "DELIVER",
          link_basis: "name_similarity_only",
          link_status: "proposed",
          alternate_activity_refs: ["ACT-ALT-GEN"],
        },
      },
      {
        finding_id: "F-SCEN-1",
        type: "scenario_result",
        subject_key: "SK-SCEN-1",
        severity: "review",
        statement: "Bidder A claim scenario",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "medium" },
        evidence_ids: [],
        payload: {
          scenario_label: "Bidder A",
          item_id: "GEN-1",
          risk_class: "watch",
          finish_shift_p50_wd: 2,
          finish_shift_p80_wd: 8,
          clock_start_used: "PO_PLACED",
          clock_variant: "stated",
          column_basis: "claim_range",
          delivery_evidence_id: "E-SCHED-1",
          prequal_screen_result: "criteria_met",
          prequal_valid_until: "2027-01-01",
        },
      },
      {
        finding_id: "F-SRA-1",
        type: "risk_analysis",
        subject_key: "SK-SRA-1",
        severity: "info",
        statement: "Monte Carlo SRA",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          computation_id: "CMP-SRA-1",
          finish_p50_date: "2027-08-01",
          finish_p80_date: "2027-09-01",
          iterations: 1000,
          seed: 42,
          sensitivity_delta_p80_wd: 4,
          shape_sensitive: true,
          criticality_index: { "GEN-1": 0.42 },
        },
      },
      {
        finding_id: "F-CC-1",
        type: "cpm_cross_check",
        subject_key: "SK-CC-1",
        severity: "info",
        statement: "0 mismatches against mpxj_primavera",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          compared_count: 100,
          computation_id: "CMP-CC-1",
          max_abs_diff_working_days: 0,
          mismatched_activity_refs: [],
          reference: "mpxj_primavera",
        },
      },
    ],
    handoff_requests: [],
    model_runtime: null,
    open_items: [
      {
        open_item_id: "OI-LINK-GEN",
        reason_code: "LINK_UNCONFIRMED",
        owner_role: "project_controls",
        from_role: "schedule_delivery_risk",
        blocking: false,
        deadline: null,
        question: "Confirm GEN-1 DELIVER activity link",
        needed: "LinkConfirmationDecision",
        answer_schema: {},
        finding_ids: ["F-LINK-GEN"],
      },
    ],
    request_id: "REQ-SR-1",
    result_id: "RES-SR-1",
    review: { reviewer_role: null, status: "NOT_REQUIRED" },
    run: {
      run_id: "RUN-SR-1",
      mode: "pipeline",
      prompt_version: "1.0.0",
      rule_pack_version: "1.0.0",
      profile_hash: "prof-1",
      duration_ms: 500,
      cost_estimate: 0,
      budget_used: { tools: 4, tokens: 0 },
      capability_downgrade: false,
      egress_log_ref: null,
      reviewer_same_family: false,
      weights_sha256: null,
    },
    schema_version: "1.0.0",
    specialist: { id: "schedule_delivery_risk", version: "1.0.0" },
    status: "complete",
    summary: "1 can_delay_finish, 1 watch",
    valid_until: null,
  };
}

describe("DeliveryRiskPanel", () => {
  it("sorts items by decision_date ascending and preserves domain crosscheck events", () => {
    const env = makeScheduleEnvelope();
    const events: RunEvent[] = [
      evBase(1, "gate.fired", { rule_id: "SR-7", effect: "review", finding_ids: ["F-CLASS-GEN"] }),
      evBase(2, "domain.schedule_delivery_risk.cpm_crosscheck", {
        computation_id: "CMP-CC-1",
        reference: "mpxj_primavera",
        max_abs_diff_working_days: 0,
        mismatched_count: 0,
      }),
    ];
    const model = selectScheduleRiskPanel(env, events, initialState("RUN-SR-1"));
    expect(model.items.map((i) => i.itemId)).toEqual(["UPS-1", "GEN-1"]);
    expect(model.crossChecks).toHaveLength(2);
    expect(model.gates[0]!.ruleId).toBe("SR-7");
  });

  it("renders HealthStrip, assumption hatching, ScenarioMatrix claim low/high (never P50/P80), and weak link pending->confirmed->failed", async () => {
    const mockPost = vi.mocked(postControl);
    let resolveAck!: (val: { command_id: string; command: string; state: "applied"; reason: null; detail: Record<string, unknown> }) => void;
    mockPost.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveAck = resolve;
        }),
    );

    const env = makeScheduleEnvelope();
    render(
      <DeliveryRiskPanel
        envelope={env}
        events={[evBase(1, "gate.fired", { rule_id: "SR-BLOCK", effect: "blocked", finding_ids: ["F-CLASS-GEN"] })]}
        state={initialState("RUN-SR-1")}
        evidenceHref={(eid, fid) => `/evidence/DOC-XER-1/1?evidence=${eid}&finding=${fid ?? ""}`}
      />,
    );

    expect(screen.getByText("restricted")).toBeInTheDocument();
    expect(screen.getByText("SR-BLOCK: blocked").closest("[data-status]")).toHaveAttribute("data-status", "blocking");
    fireEvent.click(screen.getByTestId("health-tile-DCMA-01"));
    expect(screen.getByTestId("check-detail-DCMA-01")).toHaveTextContent("ACT-101, ACT-102");

    // Scenario matrix uses claim low / claim high headers
    const scenSection = screen.getByRole("region", { name: "Bidder delivery scenarios" });
    expect(within(scenSection).getByText("claim low")).toBeInTheDocument();
    expect(within(scenSection).getByText("claim high")).toBeInTheDocument();
    expect(within(scenSection).queryByText("P50")).not.toBeInTheDocument();

    // SRA shows P50/P80 and shape sensitive without P90
    const sraSection = screen.getByRole("region", { name: "Schedule risk analysis" });
    expect(within(sraSection).getByText("shape sensitive")).toBeInTheDocument();
    expect(within(sraSection).queryByText(/P90/)).not.toBeInTheDocument();

    // Weak link shows pending until server acknowledges, sends real open_item_id & schedule_version_id
    fireEvent.click(screen.getByTestId("confirm-link-btn-GEN-1"));
    fireEvent.submit(screen.getByTestId("confirm-link-form"));
    expect(screen.getByText(/pending \(ACT-DEL-GEN\)/)).toBeInTheDocument();
    expect(mockPost).toHaveBeenCalledWith(
      expect.objectContaining({
        command: "answer_open_item",
        args: expect.objectContaining({
          open_item_id: "OI-LINK-GEN",
          answer: expect.objectContaining({ schedule_version_id: "SCHED-V1" }),
        }),
      }),
    );

    await act(async () => {
      resolveAck({ command_id: "CMD-1", command: "answer_open_item", state: "applied", reason: null, detail: {} });
    });
    expect(screen.getByText(/confirmed \(ACT-DEL-GEN\)/)).toBeInTheDocument();

    // Failed acknowledgement renders failed, never confirmed
    mockPost.mockRejectedValueOnce(new Error("answer route offline"));
    fireEvent.click(screen.getByTestId("confirm-link-btn-GEN-1"));
    await act(async () => {
      fireEvent.submit(screen.getByTestId("confirm-link-form"));
    });
    expect(screen.getByText(/failed \(ACT-DEL-GEN\)/)).toBeInTheDocument();
  });

  it("treats weak LinkBasis OR proposed status as weak and does not invent driving paths from links", () => {
    const env = makeScheduleEnvelope();
    env.findings.push({
      finding_id: "F-LINK-CONF-WEAK",
      type: "item_link",
      subject_key: "SK-LINK-CW",
      severity: "review",
      statement: "Confirmed model inference link",
      confidence: { kind: "match", method: "code", calibration: "uncalibrated", band: "medium" },
      evidence_ids: [],
      payload: {
        item_id: "UPS-1",
        activity_ref: "ACT-MFG-UPS",
        chain_stage: "MANUFACTURE",
        link_basis: "model_inference",
        link_status: "confirmed",
        alternate_activity_refs: [],
      },
    });
    const model = selectScheduleRiskPanel(env, [], initialState("RUN-SR-1"));
    expect(model.links.every((l) => l.weak)).toBe(true);

    render(<DrivingPathGraph items={model.items.map((i) => ({ ...i, finishEffects: [] }))} cycles={[]} traceSummaries={[]} />);
    expect(screen.getByText("No driving path activity refs recorded yet.")).toBeInTheDocument();
  });

  it("matches structural snapshot over schedule risk fixture", () => {
    const { container } = render(
      <DeliveryRiskPanel
        envelope={makeScheduleEnvelope()}
        events={[]}
        state={initialState("RUN-SR-1")}
        evidenceHref={(eid, fid) => `/evidence/DOC-XER-1/1?evidence=${eid}&finding=${fid ?? ""}`}
      />,
    );
    expect(container.firstChild).toMatchSnapshot();
  });
});
