/** Track C C11 console panel E2E smoke checks with network isolated to localhost. */
import { expect, test } from "@playwright/test";
import { guardNetwork } from "./helpers";

test("track c routes stay offline without external hosts", async ({ page }) => {
  const external = await guardNetwork(page);
  await page.goto("/");
  await expect(page.locator("body")).toBeVisible();
  await page.goto("/needs-you");
  await expect(page.locator("body")).toBeVisible();
  expect(external).toEqual([]);
});
