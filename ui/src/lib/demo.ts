/**
 * The guided demo run: one call of the coordinator's own tool route with the golden request of the
 * toy chain (`tests/integration/coordinator/demo.py`, the same body `make ui-demo-run` posts).
 * The answer is the run's envelope; everything shown afterwards comes from the recorded events.
 * Only the demo coordinator serves `bid_leveling.level_bids`; any other API answers 404 and the
 * caller shows that, instead of pretending a run started.
 */
import { postTool, type ToolRequest } from "./api";

export type DemoSize = "medium" | "large";

export function demoRequest(size: DemoSize): ToolRequest {
  return {
    schema_version: "1.0.0",
    project_id: "P-1",
    package_id: null,
    jurisdiction_profile_id: "private_us_conservative",
    deployment_profile_id: "cloud",
    item_ids: [],
    document_ids: ["D-A", "D-B"],
    mode: "OFFLINE_SNAPSHOT",
    snapshot_id: null,
    task: { label: "demo" },
    options: { response_format: "concise", max_findings: null, cursor: null, size_hint: size },
  };
}

/** Starts the run and resolves with its run id once the coordinator has answered. */
export async function startDemoRun(size: DemoSize): Promise<{ runId: string; status: string }> {
  const env = await postTool("bid_leveling", "level_bids", demoRequest(size));
  return { runId: env.run.run_id, status: env.status };
}
