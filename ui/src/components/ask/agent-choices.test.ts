import { describe, expect, it } from "vitest";
import type { ServedRoute } from "@/lib/served-routes";
import { agentChoices, routeTitle } from "./Composer";

const route = (specialist: string | null, tool: string): ServedRoute => ({
  kind: specialist ? "tool" : "suite",
  path: `/${specialist ?? "suite"}/${tool}`,
  specialist,
  name: `${specialist ?? "suite"}.${tool}`,
  summary: null,
});

describe("agentChoices", () => {
  it("offers each agent once, however many tools it serves, and keeps the plans", () => {
    const routes = [
      route("bid_leveling", "build_scope_baseline"),
      route("bid_leveling", "level_bids"),
      route("lead_time_prediction", "check_quote"),
      route(null, "assess_package"),
    ];
    expect(agentChoices(routes).map(routeTitle)).toEqual(["Bid leveling", "Lead time", "Full plan: assess package"]);
  });
});
