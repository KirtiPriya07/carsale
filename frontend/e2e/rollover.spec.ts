import { expect, test } from "@playwright/test";

/**
 * Long calls roll over to a follow-on session (ADR-0030). Needs a backend started with a short limit, so it is opt-in:
 *   SESSION_MAX_SECONDS=30 on the backend, then ROLLOVER_E2E=1 npx playwright test rollover
 */
test.skip(!process.env.ROLLOVER_E2E, "needs a backend with SESSION_MAX_SECONDS=30");

test("a long call rolls over to a new session and stays in assist mode", async ({ page }) => {
  const sessions: boolean[] = [];
  page.on("response", async (r) => {
    if (r.url().endsWith("/api/session") && r.request().method() === "POST") {
      sessions.push(((await r.json()) as { resumed: boolean }).resumed);
    }
  });

  await page.goto("/");
  await page.getByRole("button", { name: "Talk to Ava" }).first().click();
  await expect(page.locator("#stage")).toHaveAttribute("data-mode", "assist", { timeout: 30_000 });

  // make before break: the buyer never drops out of the conversation while the call is replaced
  await page.evaluate(() => {
    const stage = document.querySelector("#stage")!;
    const seen = ((window as unknown as { modes: string[] }).modes = [] as string[]);
    new MutationObserver(() => seen.push(stage.getAttribute("data-mode") ?? "")).observe(stage, {
      attributes: true,
      attributeFilter: ["data-mode"],
    });
  });

  await expect.poll(() => sessions.length, { timeout: 120_000 }).toBeGreaterThanOrEqual(2);
  expect(sessions.slice(0, 2)).toEqual([false, true]);
  await expect(page.locator("#stage")).toHaveAttribute("data-mode", "assist", { timeout: 30_000 });
  await expect(page.getByLabel("Message to Ava")).toBeEnabled();
  await page.waitForTimeout(5000); // the old call's closing events must not knock the new one over
  expect(await page.evaluate(() => (window as unknown as { modes: string[] }).modes)).toEqual([]);
  // and the new call answers
  const lines = page.getByRole("complementary", { name: "Assistant" }).locator("li");
  const before = await lines.count();
  await page.getByLabel("Message to Ava").fill("Show me electric cars");
  await page.getByLabel("Message to Ava").press("Enter");
  await expect(page.getByTestId("by-assistant").first()).toBeVisible({ timeout: 45_000 });
  expect(await lines.count()).toBeGreaterThan(before);
});
