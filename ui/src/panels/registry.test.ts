import { definePanel, domainKinds, PANELS, panelFor } from "./index";

describe("panel registry", () => {
  it("registers Reviewer and Track B specialist panels", () => {
    expect(PANELS.map((p) => p.specialist)).toEqual([
      "reviewer_challenger",
      "spec_submittal_compliance",
      "schedule_delivery_risk",
      "bid_leveling",
    ]);
    expect(panelFor("reviewer_challenger")?.title).toBe("Reviewer challenges");
    expect(panelFor("spec_submittal_compliance")?.title).toBe("Compliance matrix");
    expect(panelFor("schedule_delivery_risk")?.title).toBe("Schedule & delivery risk");
    expect(panelFor("bid_leveling")?.title).toBe("Leveling grid");
    expect(panelFor("lead_time_prediction")).toBeUndefined();
  });

  it("prefixes domain event keys with domain.<specialist_id>.", () => {
    expect(domainKinds()).toEqual([
      "domain.schedule_delivery_risk.cpm_crosscheck",
      "domain.bid_leveling.isolation_check",
    ]);
    const p = definePanel({
      specialist: "lead_time_prediction",
      title: "Lead time",
      component: () => null,
      domainEvents: ["row_accepted"],
    });
    expect(domainKinds([p])).toEqual(["domain.lead_time_prediction.row_accepted"]);
  });
});
