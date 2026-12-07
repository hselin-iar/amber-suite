/**
 * Ask Amber (the chat front door) against the real coordinator on the e2e server: the stand-in
 * router picks a published route, the run streams in as the response, a handoff gate is released
 * inline, and "Continue the run" re-calls the same request so the released handoffs run.
 */
import { expect, test } from "@playwright/test";
import { guardNetwork } from "./helpers";

test("6. ask amber: route a request, watch it run, release its gates, continue", async ({ page }) => {
  const external = await guardNetwork(page);
  await page.goto("/");
  await expect(page.locator("main h1")).toHaveText(/Ask Amber/);

  const input = page.getByRole("textbox", { name: "Ask the specialists" });
  await input.fill("Draft an email to the vendor");
  await expect(page.locator(".route-miss")).toContainText("can route these on this API");
  await expect(page.getByRole("button", { name: /Send/ })).toBeDisabled();

  await input.fill("Run a full award-readiness assessment of the package");
  await expect(page.locator(".route-pill")).toHaveText(/assess package/);
  await expect(page.locator("#ask-size")).toHaveValue("large");
  await page.getByRole("button", { name: /Attach from this package/ }).click();
  await page.getByRole("group", { name: "Documents in this package" }).getByRole("button", { name: /D-A/ }).click();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /Send/ }).click();

  await expect(page).toHaveURL(/\?t=THR-/);
  await expect(page.getByRole("article", { name: "Your request" })).toContainText("award-readiness");
  const first = page.locator(".turn").first();
  await expect(first.locator(".wl-node").first()).toBeVisible();
  await expect(first.getByRole("figure", { name: "Locate timeline" })).toBeVisible();

  // a Large plan holds each handoff behind the operator gate
  const gates = first.locator(".gate-card");
  await expect(gates).toHaveCount(2, { timeout: 20_000 });
  for (let i = 0; i < 2; i += 1) {
    await gates.nth(i).getByRole("button", { name: "Release" }).click();
    await expect(gates.nth(i)).toHaveAttribute("data-state", "released");
  }
  await first.getByRole("button", { name: "Continue the run" }).click();
  await expect(page.locator(".turn")).toHaveCount(2, { timeout: 20_000 });
  await expect(page.locator(".turn").nth(1)).toContainText("continued");
  await expect(page.locator(".turn").nth(1).locator('.wl-node[data-paint="orange"]')).toBeVisible({ timeout: 20_000 });

  // the thread is kept on the desk and listed on the front door
  await page.getByRole("link", { name: /New thread/ }).click();
  await expect(page.locator(".history").first()).toContainText("award-readiness");
  expect(external).toEqual([]);
});
