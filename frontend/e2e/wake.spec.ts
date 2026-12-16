import { expect, test } from "@playwright/test";

/** A sleeping API: the first visit of a session gets the wake screen, later tabs go straight in. */
test("covers the wake-up once per browser session", async ({ context, page }) => {
  let asleep = true;
  await context.route("**/api/vehicles?*", (route) => (asleep ? route.fulfill({ status: 503, body: "waking" }) : route.continue()));

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Waking up the showroom" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Talk to Ava" })).toHaveCount(0);
  await page.getByRole("button", { name: "Beep the car" }).click();
  await expect(page.getByText("beep beep!")).toBeVisible();
  await page.getByRole("button", { name: "Catch the star" }).first().click({ force: true }); // it bobs forever
  await expect(page.getByText("1 caught")).toBeVisible();
  await page.screenshot({ path: "e2e/shots/wake.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "e2e/shots/wake-mobile.png" });
  await page.setViewportSize({ width: 1280, height: 720 });

  asleep = false;
  await expect(page.locator("li[id^='tile-']").first()).toBeVisible({ timeout: 30_000 });

  const second = await context.newPage();
  await second.goto("/");
  await expect(second.locator("li[id^='tile-']").first()).toBeVisible({ timeout: 30_000 });
  await expect(second.getByRole("heading", { name: "Waking up the showroom" })).toHaveCount(0);
});
