import { definePanel, domainKinds, PANELS, panelFor } from "./index";

describe("panel registry", () => {
  it("registers Track C panels cleanly", () => {
    expect(PANELS.map((p) => p.specialist)).toEqual([
      "lead_time_prediction",
      "product_discovery",
      "vendor_discovery",
      "vendor_prequalification",
    ]);
    expect(panelFor("lead_time_prediction")?.title).toBe("Lead time");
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
