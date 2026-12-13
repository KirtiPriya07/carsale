"use client";

/**
 * Tells the server which cars are on the buyer's screen, fully or partly, and how many sit in a row, so "how many
 * can you see" or "bottom right" mean what the buyer sees. Only the browser can know this: it depends on the screen
 * size, the scroll position, zoom, and whatever is lying over the grid.
 */
import { useEffect } from "react";

import { assistant } from "@/features/assistant/controller";
import type { VehicleCard } from "@/lib/protocol";
import { useUI } from "@/stores/ui-store";

const SETTLE_MS = 200; // after a scroll or resize
const RECHECK_MS = 1_000; // catches what fires no event: panels sliding in, toasts, images, tiles animating
const FULL = 0.9; // share of a card that must be visible to call it fully on screen
const SEEN = 0.5; // half the photo, or half the card, and a buyer would count it as a car on their screen
const ACROSS = [0.15, 0.5, 0.85];
const DOWN = [0.1, 0.3, 0.5, 0.7, 0.9];

/** Share of `part` of a card the buyer can actually see: inside the visible viewport and not under anything else. */
function visibleShare(part: Element, tile: HTMLElement): number {
  const r = part.getBoundingClientRect();
  const v = window.visualViewport; // smaller than the window when pinch-zoomed or the keyboard is up
  const view = { left: v?.offsetLeft ?? 0, top: v?.offsetTop ?? 0, width: v?.width ?? window.innerWidth, height: v?.height ?? window.innerHeight };
  if (r.bottom <= view.top || r.top >= view.top + view.height) return 0;
  let hits = 0;
  for (const fx of ACROSS) {
    for (const fy of DOWN) {
      const x = r.left + r.width * fx;
      const y = r.top + r.height * fy;
      const inside = x >= view.left && x < view.left + view.width && y >= view.top && y < view.top + view.height;
      if (inside && tile.contains(document.elementFromPoint(x, y))) hits += 1;
    }
  }
  return hits / (ACROSS.length * DOWN.length);
}

export function useViewportReport(vehicles: VehicleCard[], active: boolean, covered: boolean): void {
  useEffect(() => {
    if (!active || covered) return; // behind a dialog, the last layout stands
    let timer: ReturnType<typeof setTimeout> | undefined;
    let last = "";
    const report = () => {
      const tiles = vehicles.flatMap((v) => {
        const el = document.getElementById(`tile-${v.id}`);
        if (!el) return [];
        const card = visibleShare(el, el);
        // the photo is how a car is recognised: a row showing only its pictures at the bottom edge counts
        const photo = visibleShare(el.querySelector("img")?.parentElement ?? el, el);
        return [{ id: v.id, el, card, on: card >= SEEN || photo >= SEEN }];
      });
      if (tiles.length !== vehicles.length) return; // still rendering: the next check gets it
      const columns = Math.max(1, tiles.filter((t) => t.el.offsetTop === tiles[0].el.offsetTop).length);
      const seen = tiles.filter((t) => t.on);
      const layout = {
        grid: tiles.map((t) => t.id),
        ids: seen.map((t) => t.id),
        part: seen.filter((t) => t.card < FULL).map((t) => t.id),
        columns,
        rev: useUI.getState().resultsSeq,
      };
      const key = JSON.stringify(layout);
      if (key === last) return;
      last = key;
      assistant.viewport(layout);
    };
    const schedule = () => {
      clearTimeout(timer);
      timer = setTimeout(report, SETTLE_MS);
    };
    const unsubscribe = useUI.subscribe((s, prev) => {
      if (s.hearing && !prev.hearing) report(); // they started speaking: she must have the screen as it is now
      if (s.lastSeq !== prev.lastSeq) {
        last = ""; // the server acted and may have dropped what it knew: tell it again
        schedule();
      }
    });
    schedule();
    const recheck = setInterval(report, RECHECK_MS);
    const targets: [EventTarget, string][] = [[window, "scroll"], [window, "resize"]];
    if (window.visualViewport) targets.push([window.visualViewport, "scroll"], [window.visualViewport, "resize"]);
    for (const [target, event] of targets) target.addEventListener(event, schedule, { passive: true });
    return () => {
      unsubscribe();
      clearTimeout(timer);
      clearInterval(recheck);
      for (const [target, event] of targets) target.removeEventListener(event, schedule);
    };
  }, [vehicles, active, covered]);
}
