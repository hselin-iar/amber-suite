import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import type { Envelope } from "@/contract";
import { fold } from "@/lib/reducer";
import LeadTimePanel from "./Panel";

function leadTimeFixture(): Envelope {
  const path = join(__dirname, "..", "..", "..", "..", "fixtures", "lead_time", "estimate_lead_time.envelope.json");
  return JSON.parse(readFileSync(path, "utf8")) as Envelope;
}

describe("LeadTimePanel", () => {
  it("renders all lead-time panel sections over the fixture envelope without computing domain values", () => {
    const env = leadTimeFixture();
    const { container } = render(
      <LeadTimePanel
        envelope={env}
        events={[]}
        state={fold([])}
        evidenceHref={(eid, fid) => `/evidence/${eid}/1${fid ? `?finding=${fid}` : ""}`}
      />,
    );
    expect(screen.getByTestId("lt-panel")).toBeInTheDocument();
    expect(screen.getByTestId("lt-badge-pair")).toHaveTextContent("interval uncalibrated");
    expect(screen.getByTestId("lt-pool-strip")).toBeInTheDocument();
    expect(screen.getByTestId("lt-needby-ribbon")).toBeInTheDocument();
    expect(screen.getByTestId("lt-dedupe-graph")).toBeInTheDocument();
    expect(container.firstChild).toMatchSnapshot();
  });
});
