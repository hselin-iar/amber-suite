import { render, screen } from "@testing-library/react";
import type { Envelope, RunEvent } from "@/contract";
import { fold } from "@/lib/reducer";
import ProductDiscoveryPanel from "./Panel";

function samplePdEnvelope(): Envelope {
  return {
    schema_version: "1.0.0",
    request_id: "REQ-PD-1",
    correlation_id: "COR-PD-1",
    result_id: "R-PD-1",
    specialist: { id: "product_discovery", version: "0.1.0" },
    created_at: "2026-12-01T00:00:00Z",
    as_of: "2026-12-01",
    valid_until: null,
    status: "complete",
    summary: "Synthetic alternative discovery summary.",
    findings: [
      {
        finding_id: "F-PD-CL",
        subject_key: "SK-PD-CL",
        type: "product_discovery.substitution_clause",
        statement: "Prior Engineer review required per Div 01.",
        severity: "review",
        evidence_ids: ["EV-PD-1"],
        payload: { outcome: "PERMITTED_WITH_REQUEST", phase: "BIDDING" },
        confidence: { band: "high", kind: "extraction", calibration: "uncalibrated", method: "m" },
        freshness: "fresh",
      },
      {
        finding_id: "F-PD-RQ",
        subject_key: "SK-PD-RQ",
        type: "product_discovery.requirement_extracted",
        statement: "Enclosure NEMA 3R required.",
        severity: "info",
        evidence_ids: ["EV-PD-1"],
        payload: { requirement_id: "REQ-1", source: "SPEC", parameter: "Enclosure", operator: "=", value: "NEMA 3R", must_match: true },
        confidence: { band: "high", kind: "extraction", calibration: "uncalibrated", method: "m" },
        freshness: "fresh",
      },
      {
        finding_id: "F-PD-CAND",
        subject_key: "SK-PD-CAND",
        type: "product_discovery.candidate_product",
        statement: "Candidate SYN-Alt Gen Set 500 kVA.",
        severity: "info",
        evidence_ids: ["EV-PD-2"],
        payload: {
          product_id: "PRD-1",
          maker_entity_text: "SYN-Alt Power",
          model: "AP-500",
          identity_status: "VERIFIED_MAKER_DOMAIN",
          check_status: "DISCOVERED_UNCHECKED",
        },
        confidence: { band: "medium", kind: "extraction", calibration: "uncalibrated", method: "m" },
        freshness: "fresh",
      },
      {
        finding_id: "F-PD-COMP",
        subject_key: "SK-PD-COMP",
        type: "product_discovery.candidate_completeness",
        statement: "Candidate completeness summary.",
        severity: "info",
        evidence_ids: ["EV-PD-2"],
        payload: {
          product_id: "PRD-1",
          rank_position: 1,
          sort_key: ["0001", "PRD-1"],
          listed_as: "SHORTLIST_FOR_REVIEW",
          required_evidenced: 1,
          required_total: 1,
        },
        confidence: { band: "high", kind: "extraction", calibration: "uncalibrated", method: "m" },
        freshness: "fresh",
      },
      {
        finding_id: "F-PD-CELL",
        subject_key: "SK-PD-CELL",
        type: "product_discovery.matrix_cell",
        statement: "Enclosure meets NEMA 3R.",
        severity: "info",
        evidence_ids: ["EV-PD-2"],
        payload: { requirement_id: "REQ-1", product_id: "PRD-1", status: "MET_BY_EVIDENCE", offered_value: "NEMA 3R" },
        confidence: { band: "high", kind: "extraction", calibration: "uncalibrated", method: "m" },
        freshness: "fresh",
      },
    ],
    evidence: [],
    handoff_requests: [],
    open_items: [],
    assumptions: [],
    depends_on: [],
    checks_run: [],
    errors: [],
    model_runtime: null,
    review: { reviewer_role: null, status: "NOT_REQUIRED" },
    run: {
      run_id: "RUN-PD-1",
      prompt_version: "pd-1",
      rule_pack_version: "pd-1.0.0",
      egress_log_ref: null,
      mode: "pipeline",
      budget_used: {},
      duration_ms: 10,
      profile_hash: "0".repeat(64),
      weights_sha256: null,
      capability_downgrade: false,
      reviewer_same_family: false,
    },
  } as unknown as Envelope;
}

describe("ProductDiscoveryPanel", () => {
  it("renders clause, matrix, cards, funnel, and caught fabrication ledger cleanly", () => {
    const env = samplePdEnvelope();
    const events: RunEvent[] = [
      {
        schema_version: "1.0.0",
        event_id: "E-1",
        run_id: "RUN-PD-1",
        request_id: "REQ-PD-1",
        seq: 1,
        ts: "2026-12-01T00:00:01Z",
        kind: "domain.product_discovery.candidate_verification",
        node_id: "N-1",
        payload: { candidate_ref: "CAND-FAB", model_text: "GHOST-1", identity_status: "POSSIBLE_MATCH", released: false, gates: ["PD-V1"] },
      },
      {
        schema_version: "1.0.0",
        event_id: "E-2",
        run_id: "RUN-PD-1",
        request_id: "REQ-PD-1",
        seq: 2,
        ts: "2026-12-01T00:00:02Z",
        kind: "finding.stale",
        node_id: "N-1",
        payload: { finding_id: "F-PD-CELL" },
      },
      {
        schema_version: "1.0.0",
        event_id: "E-3",
        run_id: "RUN-PD-1",
        request_id: "REQ-PD-1",
        seq: 3,
        ts: "2026-12-01T00:00:03Z",
        kind: "finding.recomputed",
        node_id: "N-1",
        payload: { finding_id: "F-PD-CELL" },
      },
    ] as unknown as RunEvent[];

    const { container } = render(
      <ProductDiscoveryPanel
        envelope={env}
        events={events}
        state={fold(events)}
        evidenceHref={(eid, fid) => `/evidence/${eid}/1${fid ? `?finding=${fid}` : ""}`}
      />,
    );
    expect(screen.getByTestId("pd-clause-card")).toBeInTheDocument();
    expect(screen.getByTestId("pd-comparison-matrix")).toBeInTheDocument();
    expect(screen.getByTestId("pd-candidate-PRD-1")).toHaveTextContent("SHORTLIST_FOR_REVIEW");
    expect(screen.getByTestId("pd-receipt-ledger")).toHaveTextContent("caught fabrication");
    expect(screen.getByTestId("pd-freshness-events")).toHaveTextContent("finding.recomputed");
    expect(container.firstChild).toMatchSnapshot();
  });
});
