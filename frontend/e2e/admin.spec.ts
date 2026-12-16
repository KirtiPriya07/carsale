import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8010";
const TOKEN = process.env.ADMIN_TOKEN ?? "";

test("admin: auth, overview KPIs, transcript with tool cards and RAG", async ({ page, request }) => {
  test.skip(!TOKEN, "ADMIN_TOKEN not set");

  // unauthenticated access is redirected to login; a wrong password is rejected
  await page.goto(`${API}/admin/overview`);
  await expect(page).toHaveURL(/\/admin\/login/);
  await page.locator("input[name=username]").fill("admin");
  await page.locator("input[name=password]").fill("definitely-wrong");
  await page.getByRole("button", { name: /sign in|login/i }).click();
  await expect(page).toHaveURL(/\/admin\/login/);

  await page.locator("input[name=username]").fill("admin");
  await page.locator("input[name=password]").fill(TOKEN);
  await page.getByRole("button", { name: /sign in|login/i }).click();
  await expect(page).not.toHaveURL(/\/admin\/login/);

  await page.goto(`${API}/admin/overview`);
  await expect(page.getByText("Spend today")).toBeVisible();
  await expect(page.getByText("Tool latency")).toBeVisible();
  await page.screenshot({ path: "e2e/shots/admin-1-overview.png", fullPage: true });

  // sidebar -> session list -> open a recent VOICE session (those contain tool calls and RAG fetches)
  await page.locator("#navbar-menu").getByRole("link", { name: "Transcript" }).click();
  await page.getByRole("row").filter({ hasText: "voice" }).filter({ hasText: "user" }).first().getByRole("link", { name: "Open" }).click();
  await expect(page.getByText("Conversation, tool decisions and RAG")).toBeVisible();
  await page.locator("details.tool-card summary").first().click();
  await page.screenshot({ path: "e2e/shots/admin-2-transcript.png", fullPage: true });

  for (const [path, shot] of [["demand-gap", "3-demand"], ["security-event", "4-security"], ["session", "5-sessions"]]) {
    await page.goto(`${API}/admin/${path}/list`);
    await expect(page.getByRole("heading").first()).toBeVisible(); // lists can be legitimately empty
    await page.screenshot({ path: `e2e/shots/admin-${shot}.png` });
  }

  // the admin is not indexable
  const r = await request.get(`${API}/admin/login`);
  expect(r.headers()["x-robots-tag"]).toContain("noindex");
});
