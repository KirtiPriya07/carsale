import { expect, test, type Page } from "@playwright/test";

/** What the app tells the server is on screen, checked against plain geometry at many sizes and scroll positions. */
const SIZES = [
  [1920, 1080], [1440, 2200], [1440, 900], [1280, 720], [1024, 600], [820, 1180], [390, 844],
] as const;

type Layout = { grid: string[]; ids: string[]; part: string[]; columns: number };

/** Visible area of each card: inside the window, minus the assistant panel. */
const measure = (page: Page) =>
  page.evaluate(() => {
    const panel = document.querySelector('aside[aria-label="Assistant"]')?.getBoundingClientRect();
    const tiles = [...document.querySelectorAll<HTMLElement>("li[id^='tile-']")];
    const overlap = (a0: number, a1: number, b0: number, b1: number) => Math.max(0, Math.min(a1, b1) - Math.max(a0, b0));
    const rects = tiles.map((t) => t.getBoundingClientRect());
    const shareOf = (r: DOMRect) => {
      const x0 = Math.max(r.left, 0), x1 = Math.min(r.right, innerWidth), y0 = Math.max(r.top, 0), y1 = Math.min(r.bottom, innerHeight);
      const inWindow = overlap(x0, x1, -1e9, 1e9) * overlap(y0, y1, -1e9, 1e9);
      const hidden = panel ? overlap(x0, x1, panel.left, panel.right) * overlap(y0, y1, panel.top, panel.bottom) : 0;
      return Math.max(0, inWindow - hidden) / (r.width * r.height);
    };
    return {
      grid: tiles.map((t) => t.id.slice(5)),
      columns: rects.filter((r) => Math.abs(r.top - rects[0].top) < 2).length,
      card: rects.map(shareOf),
      photo: tiles.map((t) => shareOf(t.querySelector("img")!.parentElement!.getBoundingClientRect())),
    };
  });

test("reports the cars on screen correctly at any size and scroll position", async ({ page }) => {
  test.setTimeout(300_000);
  let latest: Layout | null = null;
  page.on("websocket", (ws) =>
    ws.on("framesent", (f) => {
      const m = JSON.parse(String(f.payload));
      if (m.kind === "ui.event" && m.type === "viewport") latest = m.payload as Layout;
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Talk to Ava" }).first().click();
  await expect(page.getByLabel("Message to Ava")).toBeEnabled({ timeout: 40_000 });
  await expect(page.locator("li[id^='tile-']").first()).toBeVisible();

  const failures: string[] = [];
  for (const [width, height] of SIZES) {
    await page.setViewportSize({ width, height });
    await page.waitForTimeout(900); // the panel padding animates
    const counts: string[] = [];
    for (const to of ["top", "results", "+170", "+330", "middle", "bottom"]) {
      await page.evaluate((to) => {
        const results = document.getElementById("results")!.getBoundingClientRect().top + scrollY;
        const y = to === "top" ? 0 : to === "results" ? results : to === "middle" ? document.body.scrollHeight / 2 : to === "bottom" ? document.body.scrollHeight : scrollY + Number(to);
        window.scrollTo({ top: y, behavior: "instant" });
      }, to);
      await page.waitForTimeout(1600);
      const truth = await measure(page);
      const told = latest as Layout | null;
      const where = `${width}x${height} ${to}`;
      if (!told) {
        failures.push(`${where}: nothing reported`);
        continue;
      }
      if (told.columns !== truth.columns) failures.push(`${where}: ${told.columns} columns, really ${truth.columns}`);
      if (told.grid.join() !== truth.grid.join()) failures.push(`${where}: grid differs`);
      truth.card.forEach((card, i) => {
        const id = truth.grid[i];
        const photo = truth.photo[i];
        const seen = told.ids.includes(id);
        const part = told.part.includes(id);
        // judged with a margin either side of the halfway line, where sampling may go either way
        const bad = ((card >= 0.6 || photo >= 0.65) && !seen) || (card <= 0.4 && photo <= 0.35 && seen)
          || (card >= 0.97 && part) || (seen && card <= 0.75 && !part);
        if (bad) failures.push(`${where}: ${id} card ${Math.round(card * 100)}% photo ${Math.round(photo * 100)}%, reported ${!seen ? "not on screen" : part ? "partly" : "fully"}`);
      });
      counts.push(`${to}=${told.ids.length - told.part.length}+${told.part.length}`);
    }
    console.log(`${width}x${height} (full+partly): ${counts.join("  ")}`);
  }
  expect(failures).toEqual([]);
  await page.getByRole("button", { name: /End assistant/ }).click();
});
