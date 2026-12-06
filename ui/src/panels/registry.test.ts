import { definePanel, domainKinds, PANELS, panelFor } from "./index";

describe("panel registry", () => {
  it("registers Reviewer, deployment, Track B and Track C specialist panels", () => {
    expect(PANELS.map((p) => p.specialist)).toEqual([
      "reviewer_challenger",
      "private_deployment",
      "spec_submittal_compliance",
      "schedule_delivery_risk",
      "bid_leveling",
      "lead_time_prediction",
      "product_discovery",
      "vendor_discovery",
      "vendor_prequalification",
    ]);
    expect(panelFor("reviewer_challenger")?.title).toBe("Reviewer challenges");
    expect(panelFor("private_deployment")?.title).toBe("Egress & profile");
    expect(panelFor("spec_submittal_compliance")?.title).toBe("Compliance matrix");
    expect(panelFor("schedule_delivery_risk")?.title).toBe("Schedule & delivery risk");
    expect(panelFor("bid_leveling")?.title).toBe("Leveling grid");
    expect(panelFor("lead_time_prediction")?.title).toBe("Lead time");
    expect(panelFor("vendor_prequalification")?.title).toBe("Pre-qualification");
    expect(panelFor("unknown_specialist")).toBeUndefined();
  });

  it("prefixes domain event keys with domain.<specialist_id>.", () => {
    expect(domainKinds()).toEqual([
      "domain.schedule_delivery_risk.cpm_crosscheck",
      "domain.bid_leveling.isolation_check",
      "domain.product_discovery.candidate_verification",
      "domain.vendor_discovery.channel_stats",
      "domain.vendor_discovery.candidate_verdict",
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
