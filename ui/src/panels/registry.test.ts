import { definePanel, domainKinds, PANELS, panelFor } from "./index";

describe("panel registry", () => {
  it("starts empty: panels are added by their tracks, one line each", () => {
    expect(PANELS).toEqual([]);
    expect(panelFor("bid_leveling")).toBeUndefined();
  });
  it("prefixes short domain keys with the specialist namespace", () => {
    const p = definePanel({ specialist: "lead_time_prediction", title: "Lead time", component: () => null, domainEvents: ["row_accepted"] });
    expect(domainKinds([p])).toEqual(["domain.lead_time_prediction.row_accepted"]);
  });
});
