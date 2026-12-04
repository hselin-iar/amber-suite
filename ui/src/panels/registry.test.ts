import { definePanel, domainKinds, PANELS, panelFor } from "./index";

describe("panel registry", () => {
  it("registers Track C and reviewer panels cleanly", () => {
    expect(PANELS.map((p) => p.specialist)).toEqual([
      "reviewer_challenger",
      "lead_time_prediction",
      "product_discovery",
      "vendor_discovery",
      "vendor_prequalification",
    ]);
    expect(panelFor("reviewer_challenger")?.title).toBe("Reviewer challenges");
    expect(panelFor("lead_time_prediction")?.title).toBe("Lead time");
    expect(panelFor("bid_leveling")).toBeUndefined();
    expect(domainKinds()).toEqual([
      "domain.product_discovery.candidate_verification",
      "domain.vendor_discovery.channel_stats",
      "domain.vendor_discovery.candidate_verdict",
    ]);
  });
  it("prefixes short domain keys with the specialist namespace", () => {
    const p = definePanel({ specialist: "lead_time_prediction", title: "Lead time", component: () => null, domainEvents: ["row_accepted"] });
    expect(domainKinds([p])).toEqual(["domain.lead_time_prediction.row_accepted"]);
  });
});
