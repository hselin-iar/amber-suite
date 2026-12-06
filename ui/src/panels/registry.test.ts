import { definePanel, domainKinds, PANELS, panelFor } from "./index";

describe("panel registry", () => {
  it("holds one line per registered panel", () => {
    expect(PANELS.map((p) => p.specialist)).toEqual(["reviewer_challenger", "private_deployment"]);
    expect(panelFor("reviewer_challenger")?.title).toBe("Reviewer challenges");
    expect(panelFor("private_deployment")?.title).toBe("Egress & profile");
    expect(panelFor("bid_leveling")).toBeUndefined();
  });
  it("prefixes short domain keys with the specialist namespace", () => {
    const p = definePanel({ specialist: "lead_time_prediction", title: "Lead time", component: () => null, domainEvents: ["row_accepted"] });
    expect(domainKinds([p])).toEqual(["domain.lead_time_prediction.row_accepted"]);
  });
});
