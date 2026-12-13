"use client";

/**
 * Tells the server which cars are on the buyer's screen and how many sit in a row, so "second from the left" or
 * "bottom right" mean what the buyer sees. The layout is responsive and scrolls: only the browser can know it.
 */
import { useEffect } from "react";

import { assistant } from "@/features/assistant/controller";
import type { VehicleCard } from "@/lib/protocol";

const SETTLE_MS = 400; // after a scroll, resize or the tiles' layout animation

/** Is the car's photo on screen and not under a panel or dialog? */
function seen(tile: HTMLElement): boolean {
  const r = tile.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height * 0.35);
  return tile.contains(hit);
}

export function useViewportReport(vehicles: VehicleCard[], active: boolean, covered: boolean): void {
  useEffect(() => {
    if (!active || covered) return; // behind a dialog, the last layout stands
    let timer: ReturnType<typeof setTimeout> | undefined;
    let last = ""; // per result list: the server forgets the layout whenever the results change
    const report = () => {
      const tiles = vehicles.flatMap((v) => {
        const el = document.getElementById(`tile-${v.id}`);
        return el ? [{ id: v.id, el }] : [];
      });
      if (!tiles.length) return;
      const columns = tiles.filter((t) => t.el.offsetTop === tiles[0].el.offsetTop).length;
      const ids = tiles.filter((t) => seen(t.el)).map((t) => t.id);
      const key = `${columns}:${ids.join()}`;
      if (key === last) return;
      last = key;
      assistant.viewport(ids, columns);
    };
    const schedule = () => {
      clearTimeout(timer);
      timer = setTimeout(report, SETTLE_MS);
    };
    schedule();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    // the grid also reflows without either: the panel's padding animates in, images and notes load
    const observer = new ResizeObserver(schedule);
    observer.observe(document.body);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      observer.disconnect();
    };
  }, [vehicles, active, covered]);
}
