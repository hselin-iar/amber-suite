import { fireEvent, render, screen, within } from "@testing-library/react";
import type { Envelope, RunEvent } from "@/contract";
import { initialState } from "@/lib/reducer";
import { reviewEnvelope } from "@/test/fixtures";
import { LevelingPanel } from "./Panel";
import { selectBidLevelingPanel } from "./selectors";

function evBase(seq: number, kind: string, payload: Record<string, unknown>): RunEvent {
  return {
    seq,
    event_id: `EV-${seq}`,
    run_id: "RUN-BL-1",
    request_id: "REQ-BL-1",
    correlation_id: "COR-BL-1",
    scope_id: "SCOPE-BL",
    node_id: "N-BL",
    edge_id: null,
    parent_run_id: null,
    parent_span_id: null,
    span_id: `SP-${seq}`,
    step_id: `ST-${seq}`,
    specialist: "bid_leveling",
    ts: `2026-11-28T12:00:0${seq}Z`,
    actor: "bid_leveling",
    kind,
    payload,
    payload_hash: `ph-${seq}`,
  };
}

function makeBidEnvelope(redacted = false): Envelope {
  return {
    as_of: "2026-11-28",
    assumptions: [],
    checks_run: [
      { check_id: "BL-CANARY", result: "pass", location: "isolation", message: "0 cross-bidder reads" },
    ],
    correlation_id: "COR-BL-1",
    created_at: "2026-11-28T12:00:00Z",
    depends_on: [],
    errors: [],
    evidence: [
      {
        evidence_id: "E-BID-A1",
        tier: "document_table",
        side: "bid",
        document_id: "DOC-BID-A",
        document_version_hash: "sha-bid-a",
        content_hash: "c-bid-a1",
        quote: redacted ? "[REDACTED:price]" : "Switchgear line L-1: $120,000",
        verified: true,
        locator: { page: 2, bbox: [20, 40, 200, 54], table_id: "T1", row: 1 },
        verifier_log: { V1: "pass", compute_leveling: "1.0.0" },
      },
    ],
    findings: [
      {
        finding_id: "F-MAP-A1",
        type: "line_mapping",
        subject_key: "SK-MAP-A1",
        severity: "info",
        statement: "Mapped L-1 for A",
        confidence: { kind: "match", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: ["E-BID-A1"],
        payload: {
          package_id: "PKG-1",
          bidder_id: "BID-A",
          baseline_line_id: "L-1",
          mapping_status: "included",
          agreement: "exact",
        },
      },
      {
        finding_id: "F-ADJ-A1",
        type: "adjustment",
        subject_key: "SK-ADJ-A1",
        severity: "review",
        statement: redacted ? "[REDACTED:price]" : "Estimated plug on L-2",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "medium" },
        evidence_ids: ["E-BID-A1"],
        values: redacted ? [{ field: "low_amount", status: "missing", value: null }] : [],
        payload: {
          package_id: "PKG-1",
          bidder_id: "BID-A",
          baseline_line_id: "L-2",
          bucket: "estimated",
          computation_id: "CMP-BL-A",
          currency: "USD",
          low_amount: redacted ? "[REDACTED:price]" : 15000,
          high_amount: redacted ? "[REDACTED:price]" : 25000,
          plug_basis: "P4_human",
        },
      },
      {
        finding_id: "F-RANGE-A",
        type: "leveled_range",
        subject_key: "SK-RANGE-A",
        severity: "info",
        statement: redacted ? "[REDACTED:price]" : "BID-A leveled range",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: ["E-BID-A1"],
        values: redacted ? [{ field: "leveled_low_amount", status: "missing", value: null }] : [],
        payload: {
          package_id: "PKG-1",
          bidder_id: "BID-A",
          bidder_state: "levelable",
          holds: [],
          currency: "USD",
          computation_id: "CMP-BL-A",
          range_open: true,
          unpriced_line_count: 1,
          base_price_amount: redacted ? "[REDACTED:price]" : 120000,
          stated_adjustment_amount: redacted ? "[REDACTED:price]" : 0,
          estimated_adjustment_low_amount: redacted ? "[REDACTED:price]" : 15000,
          estimated_adjustment_high_amount: redacted ? "[REDACTED:price]" : 25000,
          leveled_low_amount: redacted ? "[REDACTED:price]" : 135000,
          leveled_high_amount: redacted ? "[REDACTED:price]" : 145000,
          adjustment_finding_ids: ["F-ADJ-A1"],
        },
      },
      {
        finding_id: "F-ORD-1",
        type: "ordering_statement",
        subject_key: "SK-ORD-1",
        severity: "info",
        statement: "Rank conditional",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        payload: {
          package_id: "PKG-1",
          ordering: "rank_conditional",
          pairs: [{ higher_bidder_id: "BID-B", lower_bidder_id: "BID-A", relation: "rank_conditional", separation_margin_amount: 10000 }],
        },
      },
      {
        finding_id: "F-COMM-A",
        type: "commercial_risk",
        subject_key: "SK-COMM-A",
        severity: "review",
        statement: redacted ? "[REDACTED:price]" : "PPI escalation clause",
        confidence: { kind: "extraction", method: "code", calibration: "uncalibrated", band: "medium" },
        evidence_ids: [],
        values: redacted ? [{ field: "exposure_trend_amount", status: "missing", value: null }] : [],
        payload: {
          package_id: "PKG-1",
          bidder_id: "BID-A",
          c_code: "C-ESC",
          escalation_index_series_id: "WPU117",
          exposure_low_amount: redacted ? "[REDACTED:price]" : 1000,
          exposure_trend_amount: redacted ? "[REDACTED:price]" : 3000,
          exposure_high_amount: redacted ? "[REDACTED:price]" : 5000,
          proxy: true,
          index_values_preliminary: true,
          severity_basis: "rule",
        },
      },
      {
        finding_id: "F-SCR-A",
        type: "price_screen",
        subject_key: "SK-SCR-A",
        severity: "review",
        statement: "Screen flag",
        confidence: { kind: "judgment", method: "code", calibration: "uncalibrated", band: "high" },
        evidence_ids: [],
        values: redacted ? [{ field: "distance_pct", status: "missing", value: null }] : [],
        payload: {
          package_id: "PKG-1",
          bidder_id: "BID-A",
          screen_id: "PS-WB-ABS",
          benchmark_kind: "estimate",
          benchmark_n: 4,
          distance_pct: redacted ? "[REDACTED:price]" : -22.5,
          threshold: -20,
          fired: true,
          computation_id: "CMP-SCR-A",
        },
      },
    ],
    handoff_requests: [],
    model_runtime: null,
    open_items: [],
    request_id: "REQ-BL-1",
    result_id: "RES-BL-1",
    review: { reviewer_role: null, status: "NOT_REQUIRED" },
    run: {
      run_id: "RUN-BL-1",
      mode: "pipeline",
      prompt_version: "1.0.0",
      rule_pack_version: "1.0.0",
      profile_hash: "prof-1",
      duration_ms: 480,
      cost_estimate: 0,
      budget_used: { tools: 5, tokens: 0 },
      capability_downgrade: false,
      egress_log_ref: null,
      reviewer_same_family: false,
      weights_sha256: null,
    },
    schema_version: "1.0.0",
    specialist: { id: "bid_leveling", version: "1.0.0" },
    status: "complete",
    summary: "1 bidder leveled",
    valid_until: null,
  };
}

describe("BidLevelingPanel", () => {
  it("renders open ranges, preliminary/proxy tags, isolation monitor, and range provenance on click", () => {
    const env = makeBidEnvelope(false);
    const events: RunEvent[] = [
      evBase(1, "domain.bid_leveling.isolation_check", {
        step_id: "ST-1",
        bidder_id: "BID-A",
        scope_ids_read: ["sc-A", "pkg-1"],
        violation: false,
      }),
      evBase(2, "finding.stale", {
        finding_id: "F-RANGE-A",
        freshness_from: "fresh",
        freshness_to: "stale",
        via: ["OI-1"],
        cause: { kind: "open_item", ref: "OI-1", version_hash: "v1" },
      }),
      evBase(3, "finding.recomputed", {
        finding_id: "F-RANGE-A",
        early_cutoff: false,
        output_hash_before: "a",
        output_hash_after: "b",
      }),
    ];
    const state = { ...initialState("RUN-BL-1"), stale: ["F-RANGE-A"] };

    render(
      <LevelingPanel
        envelope={env}
        events={events}
        state={state}
        evidenceHref={(eid, fid) => `/evidence/DOC-BID-A/2?evidence=${eid}&finding=${fid ?? ""}`}
      />,
    );

    const bar = screen.getByTestId("range-bar-BID-A");
    expect(bar).toHaveTextContent("≥ 135000 .. 145000 USD");
    expect(bar).toHaveTextContent("unpriced: 1");
    expect(bar).toHaveTextContent("stale");
    expect(bar).toHaveTextContent("recomputed");

    expect(screen.getByText("preliminary")).toBeInTheDocument();
    expect(screen.getByText("proxy")).toBeInTheDocument();
    expect(screen.getByText(/n=4/)).toBeInTheDocument();
    expect(screen.getByText("isolated")).toBeInTheDocument();

    fireEvent.click(bar);
    const prov = screen.getByTestId("range-provenance");
    expect(within(prov).getByText("P4_human")).toBeInTheDocument();
    expect(within(prov).getByText(/compute_leveling: 1\.0\.0/)).toBeInTheDocument();
  });

  it("renders 'price hidden' without numeric totals when price_view redacts findings", () => {
    const env = makeBidEnvelope(true);
    const model = selectBidLevelingPanel(env, [], initialState("RUN-BL-1"), () => null);
    expect(model.priceHidden).toBe(true);

    // Statement text containing "redact" alone must NOT trigger price redaction when values/payload are unredacted.
    const proseEnv = makeBidEnvelope(false);
    proseEnv.findings[0]!.statement = "Vendor note discusses redaction policy without price";
    const proseModel = selectBidLevelingPanel(proseEnv, [], initialState("RUN-BL-1"), () => null);
    expect(proseModel.priceHidden).toBe(false);
    expect(proseModel.rangeBars[0]!.leveledLowAmount).toBe(135000);

    render(
      <LevelingPanel
        envelope={env}
        events={[]}
        state={initialState("RUN-BL-1")}
        evidenceHref={() => null}
      />,
    );

    expect(screen.getAllByText("price hidden").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText(/135000/)).not.toBeInTheDocument();
    expect(screen.queryByText(/-22\.5/)).not.toBeInTheDocument();
  });

  it("handles the toy console_review bid_leveling envelope gracefully", () => {
    const env = reviewEnvelope();
    render(
      <LevelingPanel
        envelope={env}
        events={[]}
        state={initialState(env.run.run_id)}
        evidenceHref={() => null}
      />,
    );
    expect(screen.getByTestId("bid-leveling-panel")).toBeInTheDocument();
  });

  it("matches structural snapshot over bid leveling fixture", () => {
    const { container } = render(
      <LevelingPanel
        envelope={makeBidEnvelope(false)}
        events={[]}
        state={initialState("RUN-BL-1")}
        evidenceHref={(eid, fid) => `/evidence/DOC-BID-A/2?evidence=${eid}&finding=${fid ?? ""}`}
      />,
    );
    expect(container.firstChild).toMatchSnapshot();
  });
});
