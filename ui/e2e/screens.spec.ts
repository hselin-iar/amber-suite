/** One screenshot per route (A11 Evidence), written to $SCREENS_DIR when set. */
import { test } from "@playwright/test";
import { reviewFixture } from "./helpers";

const dir = process.env.SCREENS_DIR;

test("screenshot every route", async ({ page }) => {
  test.skip(!dir, "set SCREENS_DIR to capture screenshots");
  const fx = reviewFixture();
  const routes: [string, string][] = [
    ["ask-amber", "/"],
    ["mission-control", "/mission"],
    ["run", `/runs/${fx.runId}`],
    ["trace", `/runs/${fx.runId}/trace?step=12`],
    ["evidence", `/evidence/D-SYN-TABLE60/1?result=${fx.resultId}&evidence=${fx.evidenceIds[1]}&finding=${fx.findingIds[1]}`],
    ["readiness", "/packages/P-1/readiness"],
    ["needs-you", "/needs-you"],
    ["changes", "/changes"],
    ["audit", "/audit"],
    ["compare", `/compare?a=${fx.resultId}&b=${fx.resultId}`],
    ["scorecard", "/scorecard"],
  ];
  // mission control lists the runs this desk opened: open the review run first
  await page.goto(`/runs/${fx.runId}`);
  await page.waitForTimeout(800);
  for (const [name, r] of routes) {
    await page.goto(r);
    await page.waitForLoadState("networkidle").catch(() => undefined);
    await page.waitForTimeout(name === "evidence" ? 2000 : 700);
    await page.screenshot({ path: `${dir}/${name}.png`, fullPage: true });
  }
  await page.setViewportSize({ width: 390, height: 844 });
  for (const [name, r] of [["mobile-ask-amber", "/"], ["mobile-mission-control", "/mission"], ["mobile-run", `/runs/${fx.runId}`]] as const) {
    await page.goto(r);
    await page.waitForTimeout(800);
    await page.screenshot({ path: `${dir}/${name}.png`, fullPage: false });
  }
});
