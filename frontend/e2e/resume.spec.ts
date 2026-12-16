import { expect, test, type Page } from "@playwright/test";

/** One conversation, one session (ADR-0031): a refresh resumes it with its transcript; only "end" finishes it. */
/** Text mode has no button of its own: it is what the buyer gets when voice is unavailable. */
async function withoutVoice(page: Page) {
  await page.route("**/api/session", (route) =>
    route.request().postDataJSON()?.mode === "voice"
      ? route.fulfill({ status: 503, json: { detail: { code: "voice_unavailable", message: "Voice is unavailable" } } })
      : route.continue(),
  );
}

test("refresh keeps the conversation; ending it starts a new one next time", async ({ page }) => {
  const ids: string[] = [];
  page.on("response", async (r) => {
    if (r.url().endsWith("/api/session") && r.request().method() === "POST" && r.ok()) {
      ids.push(((await r.json()) as { session_id: string }).session_id);
    }
  });
  const stage = page.locator("#stage");
  const panel = page.getByRole("complementary", { name: "Assistant" });

  await withoutVoice(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Talk to Ava" }).first().click();
  await expect(stage).toHaveAttribute("data-mode", "assist", { timeout: 15_000 });
  await page.getByLabel("Message to Ava").fill("My name is Sam");
  await page.getByLabel("Message to Ava").press("Enter");
  await expect(panel.locator("li").nth(2)).toBeVisible({ timeout: 45_000 }); // greeting, message, reply

  await page.reload();
  await page.getByRole("button", { name: "Resume with Ava" }).click();
  await expect(stage).toHaveAttribute("data-mode", "assist", { timeout: 30_000 });
  await expect(page.getByLabel("Message to Ava")).toBeEnabled();
  await expect(panel.getByText("My name is Sam")).toBeVisible();
  await expect.poll(() => ids.length).toBe(2);
  expect(ids[1]).toBe(ids[0]);

  await page.getByRole("button", { name: /End assistant/ }).click();
  await expect(stage).toHaveAttribute("data-mode", "browse");
  await expect(page.getByRole("button", { name: "Resume with Ava" })).toHaveCount(0);
  await page.getByRole("button", { name: "Talk to Ava" }).first().click();
  await expect(stage).toHaveAttribute("data-mode", "assist", { timeout: 15_000 });
  await expect.poll(() => ids.length).toBe(3);
  expect(ids[2]).not.toBe(ids[0]);
  await page.getByRole("button", { name: /End assistant/ }).click();
});

test("voice: a refresh mid-call resumes the same session", async ({ page }) => {
  const ids: string[] = [];
  page.on("response", async (r) => {
    if (r.url().endsWith("/api/session") && r.request().method() === "POST" && r.ok()) {
      ids.push(((await r.json()) as { session_id: string }).session_id);
    }
  });
  const stage = page.locator("#stage");
  const input = page.getByLabel("Message to Ava");
  const bubbles = page.getByRole("complementary", { name: "Assistant" }).locator("li");

  await page.goto("/");
  await page.getByRole("button", { name: "Talk to Ava" }).first().click();
  await expect(input).toBeEnabled({ timeout: 40_000 });
  await expect(bubbles.first()).toBeVisible({ timeout: 40_000 });
  await page.waitForTimeout(5_000); // let the greeting finish so it is in the log

  await page.reload();
  await page.getByRole("button", { name: "Resume with Ava" }).click();
  await expect(input).toBeEnabled({ timeout: 40_000 });
  await expect(bubbles.first()).toBeVisible();
  await expect.poll(() => ids.length).toBe(2);
  expect(ids[1]).toBe(ids[0]);
  await page.getByRole("button", { name: /End assistant/ }).click();
  await expect(stage).toHaveAttribute("data-mode", "browse");
});
