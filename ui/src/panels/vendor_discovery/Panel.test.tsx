import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import type { Envelope, RunEvent } from "@/contract";
import { fold } from "@/lib/reducer";
import VendorDiscoveryPanel from "./Panel";

function vdFixture(): Envelope {
  const path = join(__dirname, "..", "..", "..", "..", "fixtures", "vendor_discovery", "find_vendors.envelope.json");
  return JSON.parse(readFileSync(path, "utf8")) as Envelope;
}

describe("VendorDiscoveryPanel", () => {
  it("renders abstained fixture and shortlist candidate + duplicate merge events cleanly", () => {
    const base = vdFixture();
    const { container: abstainedTree } = render(
      <VendorDiscoveryPanel
        envelope={base}
        events={[]}
        state={fold([])}
        evidenceHref={(eid) => `/evidence/${eid}/1`}
      />,
    );
    expect(screen.getByTestId("vd-panel")).toBeInTheDocument();
    expect(screen.getByTestId("vd-attribution")).toHaveTextContent("SAM.gov");
    expect(abstainedTree.firstChild).toMatchSnapshot();

    const populated = {
      ...base,
      status: "complete",
      findings: [
        {
          finding_id: "F-VD-C1",
          subject_key: "SK-VD-C1",
          type: "vendor_discovery.vendor_candidate",
          statement: "Active VA contractor.",
          severity: "info",
          evidence_ids: ["EV-VD-1"],
          payload: {
            company_id: "CMP-1",
            legal_name: "SYN Electric LLC",
            role: "SUBCONTRACTOR",
            role_basis: "REGISTRY_CLASS",
            identity_status: "MULTI_SOURCE_CONFIRMED",
            entity_status: "ACTIVE_PER_REGISTRY",
            rank: 1,
            sort_key: ["0001", "CMP-1"],
            tie_group: "TG-1",
            fetch_receipt_ids: ["REC-1"],
            nearest_site: { east_km: 12, north_km: -5, precision_km: 5 },
            evidence_completeness: { evidenced: 4, required: 4 },
          },
          confidence: { band: "high", kind: "extraction", calibration: "uncalibrated", method: "vd" },
          freshness: "fresh",
        },
        {
          finding_id: "F-VD-DUP",
          subject_key: "SK-VD-DUP",
          type: "vendor_discovery.possible_duplicate",
          statement: "Possible duplicate.",
          severity: "review",
          evidence_ids: ["EV-VD-1"],
          payload: {
            a: { surface_name: "SYN Electric" },
            b: { surface_name: "SYN Electric Co" },
            name_match_score: 0.94,
            shared_fields: ["postal_code"],
            contradicting_fields: [],
            band: "review",
          },
          confidence: { band: "medium", kind: "match", calibration: "uncalibrated", method: "vd" },
          freshness: "fresh",
        },
      ],
    } as unknown as Envelope;

    const events = [
      {
        schema_version: "1.0.0",
        event_id: "E-VD-1",
        run_id: "RUN-SYN-VD-1",
        request_id: "REQ-SYN-VD-1",
        seq: 1,
        ts: "2026-12-01T00:00:01Z",
        kind: "domain.vendor_discovery.channel_stats",
        node_id: "N-1",
        payload: { channel: "REGISTRY_FEDERAL", queried: 1, fetched: 1, proposed: 1, kept: 1, ranked: 1, terms_restricted: false, unavailable: false },
      },
      {
        schema_version: "1.0.0",
        event_id: "E-VD-2",
        run_id: "RUN-SYN-VD-1",
        request_id: "REQ-SYN-VD-1",
        seq: 2,
        ts: "2026-12-01T00:00:02Z",
        kind: "finding.stale",
        node_id: "N-1",
        payload: { finding_id: "F-VD-C1" },
      },
    ] as unknown as RunEvent[];

    render(
      <VendorDiscoveryPanel
        envelope={populated}
        events={events}
        state={fold(events)}
        evidenceHref={(eid) => `/evidence/${eid}/1`}
      />,
    );
    expect(screen.getByTestId("vd-shortlist-table")).toHaveTextContent("order by id is arbitrary");
    expect(screen.getByTestId("vd-receipt-drawer")).toHaveTextContent("REC-1");
    expect(screen.getByTestId("vd-duplicate-pairs")).toHaveTextContent("SYN Electric");
    expect(screen.getByTestId("vd-channel-funnel")).toBeInTheDocument();
  });
});
