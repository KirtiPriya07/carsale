import { expect, test } from "@playwright/test";

/** "Talk to Ava" starts as a text chat; the mic button is what turns it into a voice conversation, and back. */
test("starts in text, becomes voice on unmute, and returns to text on mute", async ({ page }) => {
  // record microphone requests and whether Ava's audio output is silenced
  await page.addInitScript(() => {
    const w = window as unknown as { micRequests: number; audios: HTMLAudioElement[] };
    w.micRequests = 0;
    w.audios = [];
    const getUserMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = (c) => {
      w.micRequests += 1;
      return getUserMedia(c);
    };
    const Native = window.Audio;
    window.Audio = function (src?: string) {
      const a = new Native(src);
      w.audios.push(a);
      return a;
    } as unknown as typeof Audio;
  });
  const probe = () =>
    page.evaluate(() => {
      const w = window as unknown as { micRequests: number; audios: HTMLAudioElement[] };
      return { mic: w.micRequests, silent: w.audios.every((a) => a.muted) };
    });
  const panel = page.getByRole("complementary", { name: "Assistant" });
  const input = page.getByLabel("Message to Ava");
  const note = panel.getByRole("note");

  await page.goto("/");
  await page.getByRole("button", { name: "Talk to Ava" }).first().click();
  await expect(input).toBeEnabled({ timeout: 40_000 });
  await expect(note).toContainText("Unmute to make it a voice conversation");
  await expect(panel.locator("li").first()).toBeVisible({ timeout: 40_000 }); // greeting arrives as text
  await input.fill("Show me black automatic cars");
  await input.press("Enter");
  await expect(page.getByTestId("by-assistant").first()).toBeVisible({ timeout: 45_000 });
  expect(await probe()).toEqual({ mic: 0, silent: true });
  await page.screenshot({ path: "e2e/shots/text-first.png" });

  await note.getByRole("button", { name: "Use voice" }).click();
  await expect(panel.getByRole("button", { name: "Mute microphone" })).toBeVisible();
  await expect(note).toHaveCount(0);
  expect(await probe()).toEqual({ mic: 1, silent: false });

  await panel.getByRole("button", { name: "Mute microphone" }).click();
  await expect(note).toBeVisible();
  expect(await probe()).toEqual({ mic: 1, silent: true });
  await page.getByRole("button", { name: /End assistant/ }).click();
});
