import { fireEvent, render, screen } from "@testing-library/react";
import type { Envelope, RunEvent } from "@/contract";
import { fold } from "@/lib/reducer";
import PrequalPanel from "./Panel";

function samplePrequalEnvelope(): Envelope {
  return {
    schema_version: "1.0.0",
    request_id: "REQ-PQ-1",
    correlation_id: "COR-PQ-1",
    result_id: "R-PQ-1",
    specialist: { id: "vendor_prequalification", version: "0.1.0" },
    created_at: "2026-12-01T00:00:00Z",
    as_of: "2026-12-01",
    valid_until: null,
    status: "complete",
    summary: "Vendor pre-qualification summary.",
    findings: [
      {
        finding_id: "F-PQ-SUM",
        subject_key: "SK-PQ-SUM",
        type: "vendor_screen_summary",
        statement: "Vendor CMP-1 missing umbrella.",
        severity: "review",
        evidence_ids: ["EV-PQ-1"],
        payload: {
          company_id: "CMP-1",
          screen_result: "insufficient_evidence",
          counts: { met: 1, unknown: 1 },
          missing_items: ["CS-1/umbrella_limit/01"],
        },
        confidence: { band: "high", kind: "extraction", calibration: "uncalibrated", method: "pq" },
        freshness: "fresh",
      },
      {
        finding_id: "F-PQ-C1",
        subject_key: "SK-PQ-C1",
        type: "criterion_result",
        statement: "General liability limit met.",
        severity: "info",
        evidence_ids: ["EV-PQ-1"],
        payload: {
          company_id: "CMP-1",
          criterion_id: "CS-1/insurance_limit/01",
          pqc_id: "PQC-04",
          template: "insurance_limit",
          criterion_status: "met",
          hard: true,
          info_only: false,
          expires_on: "2027-06-01",
        },
        confidence: { band: "high", kind: "extraction", calibration: "uncalibrated", method: "pq" },
        freshness: "fresh",
      },
      {
        finding_id: "F-PQ-C2",
        subject_key: "SK-PQ-C2",
        type: "criterion_result",
        statement: "Umbrella policy missing.",
        severity: "review",
        evidence_ids: ["EV-PQ-1"],
        payload: {
          company_id: "CMP-1",
          criterion_id: "CS-1/umbrella_limit/01",
          pqc_id: "PQC-05",
          template: "insurance_limit",
          criterion_status: "unknown",
          hard: false,
          info_only: false,
        },
        confidence: { band: "low", kind: "extraction", calibration: "uncalibrated", method: "pq" },
        freshness: "fresh",
      },
      {
        finding_id: "F-PQ-EXP",
        subject_key: "SK-PQ-EXP",
        type: "expiry_before_milestone",
        statement: "Policy expires before milestone.",
        severity: "review",
        evidence_ids: ["EV-PQ-1"],
        payload: {
          company_id: "CMP-1",
          criterion_id: "CS-1/insurance_dates/01",
          expires_on: "2027-01-15",
          milestone_label: "substantial_completion",
        },
        confidence: { band: "high", kind: "extraction", calibration: "uncalibrated", method: "pq" },
        freshness: "fresh",
      },
      {
        finding_id: "F-PQ-REG",
        subject_key: "SK-PQ-REG",
        type: "registry_possible_match",
        statement: "Possible registry name match.",
        severity: "review",
        evidence_ids: ["EV-PQ-1"],
        payload: { company_id: "CMP-1", registry_source_id: "sam", match_score: 0.85 },
        confidence: { band: "medium", kind: "match", calibration: "uncalibrated", method: "pq" },
        freshness: "fresh",
      },
    ],
    evidence: [],
    handoff_requests: [],
    open_items: [],
    assumptions: [],
    depends_on: [{ kind: "config", ref_id: "CS-1", content_hash: "abc", version: null }],
    checks_run: [],
    errors: [],
    model_runtime: null,
    review: { reviewer_role: null, status: "NOT_REQUIRED" },
    run: {
      run_id: "RUN-PQ-1",
      prompt_version: "pq-1",
      rule_pack_version: "pq-1.0.0",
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

describe("PrequalPanel", () => {
  it("highlights missing criteria when ScreenChip clicked and renders stale/recomputed events", () => {
    const env = samplePrequalEnvelope();
    const events = [
      {
        schema_version: "1.0.0",
        event_id: "E-PQ-1",
        run_id: "RUN-PQ-1",
        request_id: "REQ-PQ-1",
        seq: 1,
        ts: "2026-12-01T00:00:01Z",
        kind: "finding.stale",
        node_id: "N-1",
        payload: { finding_id: "F-PQ-C2" },
      },
      {
        schema_version: "1.0.0",
        event_id: "E-PQ-2",
        run_id: "RUN-PQ-1",
        request_id: "REQ-PQ-1",
        seq: 2,
        ts: "2026-12-01T00:00:02Z",
        kind: "finding.recomputed",
        node_id: "N-1",
        payload: { finding_id: "F-PQ-C2" },
      },
    ] as unknown as RunEvent[];

    const { container } = render(
      <PrequalPanel
        envelope={env}
        events={events}
        state={fold(events)}
        evidenceHref={(eid, fid) => `/evidence/${eid}/1${fid ? `?finding=${fid}` : ""}`}
      />,
    );
    const chip = screen.getByTestId("pq-screen-chip-CMP-1");
    fireEvent.click(chip);
    expect(chip).toHaveAttribute("aria-pressed", "true");
    expect(container.querySelector('[data-highlighted="true"]')).toBeInTheDocument();
    expect(screen.getByTestId("pq-expiry-timeline")).toHaveTextContent("substantial_completion");
    expect(screen.getByTestId("pq-registry-possible")).toBeInTheDocument();
    expect(screen.getByTestId("pq-freshness-events")).toHaveTextContent("finding.recomputed");
    expect(container.firstChild).toMatchSnapshot();
  });
});
