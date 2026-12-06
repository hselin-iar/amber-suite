import { routable, routePrompt, sizeOf } from "./ask-router";
import { servedRoutesOf, type ServedRoute } from "./served-routes";

const ROUTES: ServedRoute[] = [
  { kind: "tool", path: "/bid_leveling/level_bids", specialist: "bid_leveling", name: "bid_leveling.level_bids", summary: null },
  { kind: "tool", path: "/bid_leveling/read_value", specialist: "bid_leveling", name: "bid_leveling.read_value", summary: null },
  { kind: "tool", path: "/lead_time_prediction/read_value", specialist: "lead_time_prediction", name: "lead_time.read_value", summary: null },
  { kind: "tool", path: "/schedule_delivery_risk/read_value", specialist: "schedule_delivery_risk", name: "schedule_risk.read_value", summary: null },
  { kind: "suite", path: "/suite/assess_package", specialist: null, name: "suite.assess_package", summary: null },
];

describe("ask router (demo stand-in)", () => {
  it("routes package-wide words to the plan template", () => {
    const out = routePrompt("Assess award readiness for the switchgear package", ROUTES);
    expect(out.ok && out.choice.route.path).toBe("/suite/assess_package");
    expect(out.ok && out.choice.matched).toEqual(["assess", "readiness"]);
  });

  it("routes to the specialist with the most keyword hits, first published tool", () => {
    const out = routePrompt("Level the three bids and flag scope gaps in the quotes", ROUTES);
    expect(out.ok && out.choice.route.name).toBe("bid_leveling.level_bids");
  });

  it("picks lead time for lead-time questions", () => {
    const out = routePrompt("What lead time should we expect on the generator?", ROUTES);
    expect(out.ok && out.choice.route.specialist).toBe("lead_time_prediction");
  });

  it("falls back to the next served intent and names the unserved one", () => {
    const out = routePrompt("Find vendors and check the delivery risk", ROUTES);
    expect(out.ok).toBe(true);
    if (!out.ok) return;
    expect(out.choice.route.specialist).toBe("schedule_delivery_risk");
    expect(out.choice.unserved).toEqual(["vendor_discovery"]);
  });

  it("says when nothing matches, or when nothing matched is served", () => {
    expect(routePrompt("hello there", ROUTES)).toEqual({ ok: false, reason: "no-match", unserved: [] });
    expect(routePrompt("   ", ROUTES)).toEqual({ ok: false, reason: "empty", unserved: [] });
    expect(routePrompt("pre-qualify this vendor's insurance", ROUTES)).toEqual({
      ok: false,
      reason: "not-served",
      unserved: ["vendor_prequalification", "vendor_discovery"],
    });
  });

  it("reads the size from the words, medium by default", () => {
    expect(sizeOf("quick check of the bids")).toBe("small");
    expect(sizeOf("full assessment, end to end")).toBe("large");
    expect(sizeOf("level the bids")).toBe("medium");
  });

  it("lists only the intents this API serves", () => {
    expect(routable(ROUTES).map((r) => r.intent.target)).toEqual([
      "suite", "bid_leveling", "schedule_delivery_risk", "lead_time_prediction",
    ]);
    expect(routable([])).toEqual([]);
  });
});

describe("served routes from the API's OpenAPI document", () => {
  it("keeps plan and tool POST routes and drops reads and controls", () => {
    const doc = {
      paths: {
        "/v1/bid_leveling/level_bids": { post: { operationId: "bid_leveling__level_bids", summary: "Level bids" } },
        "/v1/suite/assess_package": { post: { operationId: "suite__assess_package" } },
        "/v1/controls": { post: {} },
        "/v1/results/{result_id}": { get: {} },
        "/v1/runs/{run_id}/state": { get: {} },
        "/v1/health": { get: {} },
      },
    };
    expect(servedRoutesOf(doc)).toEqual([
      { kind: "tool", path: "/bid_leveling/level_bids", specialist: "bid_leveling", name: "bid_leveling.level_bids", summary: "Level bids" },
      { kind: "suite", path: "/suite/assess_package", specialist: null, name: "suite.assess_package", summary: null },
    ]);
    expect(servedRoutesOf(null)).toEqual([]);
  });
});
