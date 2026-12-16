import { expect, test } from "@playwright/test";

test("browse by hand, then talk to Ava: UI follows the assistant", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => m.type() === "error" && errors.push(`console: ${m.text()}`));

  // 1. Browse mode works with no AI at all
  await page.goto("/");
  await expect(page.locator("#stage")).toHaveAttribute("data-mode", "browse");
  await expect(page.locator("li[id^='tile-']").first()).toBeVisible();
  const tiles = await page.locator("li[id^='tile-']").count();
  expect(tiles).toBeGreaterThan(10);
  await page.screenshot({ path: "e2e/shots/1-browse.png", fullPage: false });

  // a manual filter narrows the grid (REST), still no AI
  await page.getByRole("button", { name: /^Body:/ }).click();
  await page.getByRole("menuitemcheckbox", { name: "SUV" }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByText(/cars$/).first()).toBeVisible();
  await page.screenshot({ path: "e2e/shots/2-filtered.png" });

  // 2. Detail dialog opens and closes
  await page.locator("li[id^='tile-'] button[aria-label*='Open details']").first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.screenshot({ path: "e2e/shots/3-detail.png" });
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();

  // 3. Activate the assistant: the panel docks (the page keeps its colours)
  await page.getByRole("button", { name: "Talk to Ava" }).first().click();
  await expect(page.locator("#stage")).toHaveAttribute("data-mode", "assist", { timeout: 30_000 });
  await expect(page.getByRole("complementary", { name: "Assistant" })).toBeVisible();
  await page.screenshot({ path: "e2e/shots/4-assist-on.png" });

  // 4. Ava greets (live caption appears from the data channel), then we type a request
  await expect(page.getByRole("complementary", { name: "Assistant" }).locator("li").first()).toBeVisible({ timeout: 40_000 });
  const input = page.getByLabel("Message to Ava");
  await expect(input).toBeEnabled();
  await input.fill("Show me automatic SUVs under 25 grand");
  await input.press("Enter");

  // 5. The assistant drives the screen: the filter controls themselves change (ADR-0039)
  await expect(page.getByTestId("by-assistant").first()).toBeVisible({ timeout: 45_000 });
  await expect(page.getByRole("combobox", { name: "Gearbox" })).toHaveText("Automatic");
  await expect(page.getByTestId("price-range")).toContainText("£25,000");
  await expect(page.getByRole("button", { name: "Body: SUV" })).toBeVisible(); // set by hand, still there
  await page.screenshot({ path: "e2e/shots/5-ava-results.png" });

  // 6. Click a car by hand while the assistant is live: detail opens, control passes to the user
  await page.locator("li[id^='tile-'] button[aria-label*='Open details']").first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.screenshot({ path: "e2e/shots/6-manual-click.png" });
  await page.keyboard.press("Escape");

  // 7. End the assistant: browse mode returns and results stay
  await page.getByRole("button", { name: /End assistant/ }).click();
  await expect(page.locator("#stage")).toHaveAttribute("data-mode", "browse");
  await expect(page.locator("li[id^='tile-']").first()).toBeVisible();
  await page.screenshot({ path: "e2e/shots/7-ended.png" });

  expect(errors.filter((e) => !/favicon|Failed to load resource.*(404)/.test(e))).toEqual([]);
});
