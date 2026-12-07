/**
 * The run routes an Amber API publishes, read from its OpenAPI document: `POST /v1/suite/{name}`
 * (a plan template) and `POST /v1/{specialist}/{tool}` (one specialist tool). Parsing only.
 */
export interface ServedRoute {
  kind: "suite" | "tool";
  /** request path under `/v1`, e.g. `/bid_leveling/level_bids` */
  path: string;
  /** null for a plan template */
  specialist: string | null;
  /** full tool or template name, e.g. `bid_leveling.level_bids`, `suite.assess_package` */
  name: string;
  summary: string | null;
}

const NOT_RUNS = new Set(["controls", "results", "runs", "profile", "health", "documents", "scorecard", "packages"]);

export function servedRoutesOf(openapi: unknown): ServedRoute[] {
  const paths = (openapi as { paths?: Record<string, Record<string, unknown>> } | null)?.paths ?? {};
  const out: ServedRoute[] = [];
  for (const [path, ops] of Object.entries(paths)) {
    const m = /^\/v1\/([a-z0-9_]+)\/([a-z0-9_]+)$/.exec(path);
    const post = ops?.post as { operationId?: string; summary?: string } | undefined;
    if (!m || !post || NOT_RUNS.has(m[1]!)) continue;
    const [, first, second] = m as unknown as [string, string, string];
    const name = post.operationId ? post.operationId.replace("__", ".") : `${first}.${second}`;
    out.push({
      kind: first === "suite" ? "suite" : "tool",
      path: `/${first}/${second}`,
      specialist: first === "suite" ? null : first,
      name,
      summary: post.summary ?? null,
    });
  }
  return out;
}
