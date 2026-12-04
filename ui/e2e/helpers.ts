import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";

export const API = "http://127.0.0.1:8766";
const LOCAL = new Set(["127.0.0.1", "localhost", "[::1]"]);

/** The recorded review run (fixtures/events/console_review.json, written by the Python side). */
export function reviewFixture(): { runId: string; resultId: string; openItemId: string; findingIds: string[]; evidenceIds: string[] } {
  const root = fileURLToPath(new URL("../../fixtures/events/", import.meta.url));
  const body = JSON.parse(readFileSync(join(root, "console_review.json"), "utf8")) as {
    events: { run_id: string; kind: string; payload: Record<string, unknown> }[];
  };
  const env = JSON.parse(readFileSync(join(root, "console", "console_review.envelope.json"), "utf8")) as {
    result_id: string;
    open_items: { open_item_id: string; finding_ids: string[] }[];
    findings: { finding_id: string }[];
    evidence: { evidence_id: string }[];
  };
  return {
    runId: body.events[0]!.run_id,
    resultId: env.result_id,
    openItemId: env.open_items[0]!.open_item_id,
    findingIds: env.findings.map((f) => f.finding_id),
    evidenceIds: env.evidence.map((e) => e.evidence_id),
  };
}

/** Records every request the page makes to a host other than the local machine (and aborts it). */
export async function guardNetwork(page: Page): Promise<string[]> {
  const external: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (url.protocol.startsWith("http") && !LOCAL.has(url.hostname)) external.push(req.url());
  });
  await page.route(
    (url) => url.protocol.startsWith("http") && !LOCAL.has(url.hostname),
    (route) => route.abort("internetdisconnected"),
  );
  return external;
}

/** The run's whole event stream once it has finished (the SSE response ends after run.finished). */
export async function streamEvents(page: Page, runId: string) {
  const res = await page.request.get(`/api/v1/runs/${runId}/events`);
  const text = await res.text();
  return text
    .split("\n")
    .filter((l) => l.startsWith("data: "))
    .map((l) => JSON.parse(l.slice(6)) as { seq: number; kind: string; node_id: string | null; payload: Record<string, unknown> });
}

/** The reviewer-challenged run (fixtures/reviewer/console, written by the Python side). */
export function reviewerFixture(): { runId: string; openItemId: string; findingId: string; targetId: string } {
  const root = fileURLToPath(new URL("../../fixtures/reviewer/console/", import.meta.url));
  const reviewer = JSON.parse(readFileSync(join(root, "review_run.reviewer.envelope.json"), "utf8")) as {
    run: { run_id: string };
    open_items: { open_item_id: string; reason_code: string }[];
    findings: { finding_id: string; target_finding_ids: string[] }[];
  };
  return {
    runId: reviewer.run.run_id,
    openItemId: reviewer.open_items.find((o) => o.reason_code === "REVIEW_CHALLENGE")!.open_item_id,
    findingId: reviewer.findings[0]!.finding_id,
    targetId: reviewer.findings[0]!.target_finding_ids[0]!,
  };
}
