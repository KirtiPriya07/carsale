import { expect, test, type Page } from "@playwright/test";

/** The three things a buyer must be able to rely on: a real reset, "that car there", and Ava being Ava. */
test.use({ viewport: { width: 1600, height: 1000 } });
const WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"];

test("clears on command, names the car at a position, and calls herself Ava", async ({ page }) => {
  test.setTimeout(360_000);
  await page.goto("/");
  await page.getByRole("button", { name: "Talk to Ava" }).first().click();
  const input = page.getByLabel("Message to Ava");
  await expect(input).toBeEnabled({ timeout: 40_000 });
  const bubbles = page.getByRole("complementary", { name: "Assistant" }).locator("li");
  await expect(bubbles.first()).toBeVisible({ timeout: 40_000 });

  const say = async (text: string) => {
    const before = await bubbles.count();
    await input.fill(text);
    await input.press("Enter");
    await expect.poll(() => bubbles.count(), { timeout: 45_000 }).toBeGreaterThan(before + 1);
    await settled(page);
    const reply = (await bubbles.last().innerText()).trim();
    console.log(`BUYER: ${text}\nAVA:   ${reply}\n`);
    return reply;
  };
  console.log(`AVA:   ${await bubbles.first().innerText()}\n`);
  const tiles = page.locator("li[id^='tile-']");
  const colours = () => tiles.locator("p.eyebrow").allInnerTexts();

  await say("I want a diesel manual MPV with seven seats under 12 thousand pounds");
  await say("Can you remove all the previous options I was looking for, now I just want a red car for my best friend");
  await expect.poll(async () => (await colours()).length).toBeGreaterThan(0);
  expect((await colours()).filter((c) => !/red/i.test(c))).toEqual([]);
  const redCount = await tiles.count();
  expect(redCount).toBeGreaterThan(5);
  await page.screenshot({ path: "e2e/shots/reset-red.png" });

  await say("Reset every filter please");
  await expect.poll(async () => new Set((await colours()).map((c) => c.split("·")[1]?.trim())).size).toBeGreaterThan(1);
  await say("Now show me only red cars");

  await page.locator("#results").evaluate((el) => el.scrollIntoView({ block: "start" }));
  await page.mouse.wheel(0, 120);
  await page.waitForTimeout(1500);
  // what is really on screen, measured independently of the app's own reporting: its photo, or half its card
  const onScreen = await tiles.evaluateAll((els) =>
    els.flatMap((el) => {
      const r = el.getBoundingClientRect();
      const photoMiddle = r.top + r.width * 0.375; // the photo is 4:3 and tops the card
      const half = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0) >= r.height / 2;
      const full = r.top >= 0 && r.bottom <= innerHeight;
      return (photoMiddle > 0 && photoMiddle < innerHeight) || half
        ? [{ name: el.querySelector("h3")!.textContent!.trim(), top: Math.round(r.top), left: r.left, full }]
        : [];
    }),
  );
  const rows = [...new Set(onScreen.map((t) => t.top))].sort((a, b) => a - b).map((top) => onScreen.filter((t) => t.top === top).sort((a, b) => a.left - b.left));
  console.log("ON SCREEN:", rows.map((r) => r.map((t) => t.name)));
  await page.screenshot({ path: "e2e/shots/positions.png" });
  const top = rows[0];
  const bottom = rows[rows.length - 1];

  expect(await say("What is the second car from the left in the top row?")).toContain(top[1].name.split(" ")[0]);
  expect(await say("And the car in the bottom right corner?")).toContain(bottom[bottom.length - 1].name.split(" ")[0]);
  const count = await say("How many cars can you see on my screen right now?");
  const counts = [onScreen.filter((c) => c.full).length, onScreen.length];
  expect(count).toMatch(new RegExp(`\\b(${counts.flatMap((n) => [n, WORDS[n]]).join("|")})\\b`, "i"));
  await page.mouse.wheel(0, -20_000);
  await page.waitForTimeout(1500);
  const atTop = await tiles.evaluateAll((els) => els.filter((el) => el.getBoundingClientRect().top + el.getBoundingClientRect().height * 0.35 < innerHeight).length);
  console.log("IN VIEW AT TOP OF PAGE:", atTop);
  await say("I scrolled up. How many cars are on my screen now?");
  // far below the fold: she must still know it
  const last = (await tiles.last().locator("h3").innerText()).trim();
  const answer = await say("What is the very last car in the results, and compare it with the first one");
  expect(answer).not.toMatch(/can.?t see|cannot see|car's id|highlight it/i);
  await expect(page.getByRole("dialog")).toContainText(last);
  await page.keyboard.press("Escape");
  await say("Are you a real person?");
  const spoken = (await bubbles.allInnerTexts()).join("\n");
  expect(spoken).not.toMatch(/\bAI\b|artificial intelligence|language model/);
  await page.getByRole("button", { name: /End assistant/ }).click();
});

/** The last bubble has stopped growing. */
async function settled(page: Page) {
  const last = page.getByRole("complementary", { name: "Assistant" }).locator("li").last();
  let previous = "";
  await expect
    .poll(async () => {
      const now = await last.innerText();
      const same = now === previous;
      previous = now;
      return same;
    }, { intervals: [2500], timeout: 45_000 })
    .toBe(true);
}
