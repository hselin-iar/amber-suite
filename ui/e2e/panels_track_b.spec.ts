/**
 * Track B console panel E2E flows against the real `tests/e2e/server.py` coordinator + stand-ins
 * (no `page.route` API mocks; captures one screenshot per panel).
 */
import { writeFileSync } from "node:fs";
import { expect, test, type Page, type TestInfo } from "@playwright/test";
import { guardNetwork } from "./helpers";

async function capturePanel(page: Page, testInfo: TestInfo, name: string) {
  const bytes = await page.screenshot({ fullPage: true });
  await testInfo.attach(name, { body: bytes, contentType: "image/png" });
  const screensDir = process.env.SCREENS_DIR;
  if (screensDir) {
    writeFileSync(`${screensDir}/${name}.png`, bytes);
  }
}

test("compliance flow: dual-quote EvidenceViewer bboxes in CellDrawer + Q-DEV-UND stale/recompute", async ({
  page,
}, testInfo) => {
  const external = await guardNetwork(page);
  const runId = "RUN-B9-SC";
  const openItemId = "OI-B9-SC-DEV";

  await page.goto(`/runs/${runId}?item=${openItemId}`);
  const panel = page.getByTestId("compliance-panel");
  await expect(panel).toBeVisible();

  const cell = page.getByTestId("cell-REQ-01-ITEM-A");
  await expect(cell).toBeVisible();
  await cell.click();

  const drawer = page.getByTestId("cell-drawer");
  await expect(drawer).toBeVisible();
  // CellDrawer wraps EvidenceViewer with bboxes highlighted on both requirement & offered quotes over table60.pdf
  await expect(drawer.locator(".react-pdf__Page__canvas").first()).toBeVisible({ timeout: 20_000 });
  await expect(drawer.locator('.bbox[data-active="true"]')).toHaveCount(2);
  const bboxLink = drawer.getByRole("link", { name: /Open PDF bbox/ }).first();
  await expect(bboxLink).toHaveAttribute("href", /\/evidence\/D-SYN-TABLE60\/1/);

  await capturePanel(page, testInfo, "panel-compliance");
  await drawer.getByRole("button", { name: "Close cell drawer" }).click();

  const itemCard = page.getByTestId(`item-${openItemId}`);
  await itemCard.getByLabel(/Disposition/).fill("R&R requested");
  await itemCard.getByRole("button", { name: "Send answer" }).click();
  await expect(itemCard.locator('[data-status="answered"]')).toBeVisible();
  await expect(page.getByTestId("cell-REQ-01-ITEM-A")).toContainText("recomputed");
  expect(external).toEqual([]);
});

test("schedule risk flow: restricted schedule -> link fix -> inject-revision stale transition", async ({
  page,
}, testInfo) => {
  const external = await guardNetwork(page);
  const runId = "RUN-B9-SR";

  await page.goto(`/runs/${runId}`);
  const srPanel = page.getByTestId("schedule-risk-panel");
  await expect(srPanel).toBeVisible();
  await expect(srPanel.getByText("restricted", { exact: true })).toBeVisible();

  await srPanel.getByTestId("confirm-link-btn-GEN-1").click();
  await srPanel.getByRole("button", { name: "Submit confirmation" }).click();
  await expect(srPanel.getByText(/confirmed \(ACT-DEL-GEN\)/)).toBeVisible({ timeout: 10_000 });

  await capturePanel(page, testInfo, "panel-schedule_risk");

  const revRes = await page.request.post("/api/v1/controls", {
    data: {
      command_id: "CMD-B9-SR-REV",
      command: "inject_revision",
      run_id: runId,
      args: { addendum_ref: "REV-SR-2" },
    },
  });
  expect(revRes.ok()).toBe(true);
  await page.reload();
  await expect(page.getByTestId("risk-chip-GEN-1")).toContainText("stale", { timeout: 10_000 });
  expect(external).toEqual([]);
});

test("bid leveling flow: price hidden when redacted", async ({ page }) => {
  const external = await guardNetwork(page);
  await page.goto("/runs/RUN-B9-BL-HIDDEN");
  const blPanel = page.getByTestId("bid-leveling-panel");
  await expect(blPanel).toBeVisible();
  await expect(blPanel.getByText("price hidden").first()).toBeVisible();
  expect(external).toEqual([]);
});

test("bid leveling flow: PLUG_BASIS_NEEDED recomputes then inject-revision marks range column stale", async ({
  page,
}, testInfo) => {
  const external = await guardNetwork(page);
  const runId = "RUN-B9-BL-PLUG";
  const openItemId = "OI-B9-BL-PLUG";

  await page.goto(`/runs/${runId}?item=${openItemId}`);
  const bar = page.getByTestId("range-bar-BID-B");
  await expect(bar).toBeVisible();

  const itemCard = page.getByTestId(`item-${openItemId}`);
  await itemCard.getByLabel(/Plug basis/).fill("P4_human 15000 USD");
  await itemCard.getByRole("button", { name: "Send answer" }).click();
  await expect(itemCard.locator('[data-status="answered"]')).toBeVisible();
  await expect(bar).toContainText("recomputed", { timeout: 10_000 });

  await capturePanel(page, testInfo, "panel-bid_leveling");

  const revRes = await page.request.post("/api/v1/controls", {
    data: {
      command_id: "CMD-B9-BL-REV",
      command: "inject_revision",
      run_id: runId,
      args: { addendum_ref: "REV-BL-2" },
    },
  });
  expect(revRes.ok()).toBe(true);
  await page.reload();
  await expect(page.getByTestId("range-bar-BID-B")).toContainText("stale", { timeout: 10_000 });
  expect(external).toEqual([]);
});
