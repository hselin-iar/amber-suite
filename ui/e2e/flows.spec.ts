/**
 * The four console flows of DOC2-overall §2.14 / DOC4 A11 "Done when".
 * (1) live run, pause, resume, no repeated steps: the real coordinator and SSE stream;
 * (2) answer an open item, dependants recompute: the recorded review run, the answer posted as
 *     the `answer_open_item` control (served by the e2e stand-in until the coordinator has it);
 * (3) open a finding, highlighted bbox: the recorded envelope over fixtures/ingest/table60.pdf;
 * (4) every route with the network off: any request to a non-local host fails the test.
 * (5) reviewer panel (DOC3-reviewer_challenger §P.9): answering a REVIEW_CHALLENGE with a
 *     `dispute_resolution` decision shows the target's `dispute_state` as resolved after
 *     `decision.recorded` and `finding.recomputed` (answer served by the e2e stand-in).
 */
import { expect, test } from "@playwright/test";
import { API, guardNetwork, reviewerFixture, reviewFixture, streamEvents } from "./helpers";

test("1. watch a run live, pause, resume with no repeated steps", async ({ page, request }) => {
  const external = await guardNetwork(page);
  const { run_id: runId } = (await (await request.post(`${API}/e2e/live`)).json()) as { run_id: string };
  await page.goto(`/runs/${runId}`);
  const bar = page.getByRole("toolbar", { name: "Run controls" });
  await expect(bar.locator('[data-status="running"]')).toBeVisible();
  // live: the first node is in flight on the line plan, and the timeline draws
  await expect(page.locator(".lp-lane").first()).toBeVisible();
  await expect(page.getByRole("figure", { name: "Locate timeline" })).toBeVisible();

  await bar.getByRole("button", { name: "Pause" }).click();
  await expect(bar.locator('[data-status="paused"]')).toBeVisible();
  await expect(bar.getByRole("status")).toContainText("pause_run");

  // Let the in-flight step finish while paused: nothing new may be scheduled.
  await request.post(`${API}/e2e/release`);
  await page.waitForTimeout(1500);
  const paused = await (await page.request.get(`/api/v1/runs/${runId}/state`)).json();
  expect(paused.paused).toBe(true);
  const started = Object.values(paused.nodes as Record<string, { status: string; specialist: string }>)
    .filter((n) => n.specialist === "lead_time_prediction" && n.status !== "planned");
  expect(started).toEqual([]);

  await bar.getByRole("button", { name: "Resume" }).click();
  await expect(bar.locator(".controlbar-status [data-status]")).toHaveAttribute("data-status", "complete", { timeout: 20_000 });

  const events = await streamEvents(page, runId);
  const keys = events.filter((e) => e.kind === "step.started").map((e) => `${e.node_id}:${String(e.payload.idempotency_key)}`);
  expect(keys.length).toBeGreaterThan(0);
  expect(new Set(keys).size).toBe(keys.length);
  expect(events.map((e) => e.kind)).toEqual(expect.arrayContaining(["run.paused", "run.resumed", "run.finished"]));
  expect(external).toEqual([]);
});

test("2. answer an open item and its dependants recompute", async ({ page }) => {
  const external = await guardNetwork(page);
  const fx = reviewFixture();
  await page.goto(`/runs/${fx.runId}?item=${fx.openItemId}`);
  const item = page.getByTestId(`item-${fx.openItemId}`);
  await expect(item.getByText("Line 7 prints quantity 0.15")).toBeVisible();
  await item.getByLabel(/Quantity basis/).selectOption({ label: "Ask the bidder" });
  await item.getByRole("button", { name: "Send answer" }).click();
  // The coordinator's open_item.answered event closes the item in place.
  await expect(item.locator('[data-status="answered"]')).toBeVisible();

  // The run's stream reopens from its last seq and carries the answer, stale and recompute events.
  const target = fx.findingIds[1]!;
  await page.goto(`/changes?run=${fx.runId}`);
  const rows = page.locator("tbody tr");
  await expect(rows.filter({ hasText: target }).filter({ hasText: "recomputed" })).toHaveCount(1);
  await expect(rows.filter({ hasText: target }).locator('[data-status="stale"]')).toHaveCount(2);

  await page.goto(`/needs-you`);
  await expect(page.getByRole("region", { name: "Needs you situation" })).toContainText(/Open\s*0\s*items/);
  expect(external).toEqual([]);
});

test("3. open a finding and see the highlighted bbox", async ({ page }) => {
  const external = await guardNetwork(page);
  const fx = reviewFixture();
  await page.goto(`/runs/${fx.runId}`);
  // findings sit behind their category card
  await expect(page.locator(".fgroups > li").first()).toBeVisible();
  const closed = page.locator(".fgroups button[aria-expanded='false']");
  while ((await closed.count()) > 0) await closed.first().click();
  const finding = page.getByTestId(`finding-${fx.findingIds[1]}`);
  await finding.getByRole("link", { name: /Open evidence/ }).click();
  await expect(page).toHaveURL(/\/evidence\/D-SYN-TABLE60\/1\?result=/);
  await expect(page.locator(".react-pdf__Page__canvas")).toBeVisible({ timeout: 20_000 });
  const box = page.locator(".bbox[data-active]");
  await expect(box).toBeVisible();
  const rect = await box.boundingBox();
  expect(rect && rect.width > 100 && rect.height > 5).toBeTruthy();
  await expect(page.locator(".ev-quote")).toContainText("SYN-ITEM-007");
  await expect(page.getByText("V1")).toBeVisible();
  expect(external).toEqual([]);
});

test("4. every route works with the network off (no non-local request)", async ({ page }) => {
  const external = await guardNetwork(page);
  const fx = reviewFixture();
  const routes = [
    "/",
    `/runs/${fx.runId}`,
    `/runs/${fx.runId}/trace`,
    `/evidence/D-SYN-TABLE60/1?result=${fx.resultId}`,
    "/packages",
    "/packages/P-1/readiness",
    "/needs-you",
    "/changes",
    "/audit",
    `/compare?a=${fx.resultId}&b=${fx.resultId}`,
    "/scorecard",
  ];
  for (const r of routes) {
    await page.goto(r);
    await expect(page.locator("main h1")).toBeVisible();
    await page.waitForLoadState("networkidle").catch(() => undefined);
  }
  expect(external).toEqual([]);
});

test("5. answer a reviewer challenge and the target's dispute resolves", async ({ page }) => {
  const external = await guardNetwork(page);
  const fx = reviewerFixture();
  await page.goto(`/runs/${fx.runId}?item=${fx.openItemId}`);
  const panel = page.getByTestId("reviewer-panel");
  const row = panel.getByTestId(`rv-row-${fx.findingId}`);
  await expect(row.getByText("Source mismatch")).toBeVisible();
  await expect(row.getByText("Disputed")).toBeVisible();

  await row.getByRole("button", { name: /Source mismatch/ }).click();
  const drawer = panel.getByRole("complementary", { name: "Why challenged" });
  await expect(drawer.getByRole("link", { name: "Open the producer finding" })).toHaveAttribute("href", /^\/evidence\//);

  const item = page.getByTestId(`item-${fx.openItemId}`);
  await item.getByLabel(/outcome/i).selectOption({ label: "The claim holds against its evidence" });
  await item.getByRole("button", { name: "Send answer" }).click();
  await expect(item.locator('[data-status="answered"]')).toBeVisible();

  // The stored target is read again on the next load: the dispute is resolved.
  await page.reload();
  const after = page.getByTestId("reviewer-panel").getByTestId(`rv-row-${fx.findingId}`);
  await expect(after.getByText("Resolved")).toBeVisible();
  await after.getByRole("button", { name: /Source mismatch/ }).click();
  await expect(page.getByText("Decision recorded")).toBeVisible();
  await expect(page.getByText("Target recomputed")).toBeVisible();
  expect(external).toEqual([]);
});
