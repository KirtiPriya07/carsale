"use client";

import { AnimatePresence } from "motion/react";
import { useCallback, useEffect, useRef } from "react";

import { mentionsCar } from "@/features/assistant/chat-text";
import { useUI } from "@/stores/ui-store";
import { useViewportReport } from "./useViewportReport";
import { VehicleTile } from "./VehicleTile";

const HAND_SCROLL_MS = 1500;

/** Results grid. The shimmer appears the instant the model starts a search (SEARCH_PENDING), hiding tool latency. */
export function VehicleGrid({ onOpen, onToggleShortlist }: { onOpen: (id: string) => void; onToggleShortlist: (id: string) => void }) {
  const { vehicles, pending, highlightIds, focusedId, focusTick, revealTick, captions, shortlist, mode, overlay } = useUI();
  const assist = mode !== "browse" && mode !== "degraded" && mode !== "ended";

  useViewportReport(vehicles, assist, overlay.kind !== "none");

  const scrolledByHand = useRef(0);
  useEffect(() => {
    const mark = () => (scrolledByHand.current = Date.now());
    window.addEventListener("wheel", mark, { passive: true });
    window.addEventListener("touchmove", mark, { passive: true });
    return () => {
      window.removeEventListener("wheel", mark);
      window.removeEventListener("touchmove", mark);
    };
  }, []);

  // The assistant started a search: show the cars, unless the buyer is scrolling or has a dialog open.
  const showResults = useCallback((onlyIfBelow: boolean) => {
    const el = document.getElementById("results");
    if (!el || useUI.getState().overlay.kind !== "none" || Date.now() - scrolledByHand.current < HAND_SCROLL_MS) return;
    // talk about a car must not pull a buyer who is already among the cars back to the top of the list
    if (onlyIfBelow && el.getBoundingClientRect().top < window.innerHeight / 2) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
  }, []);

  const revealed = useRef(revealTick);
  useEffect(() => {
    if (revealTick === revealed.current) return;
    revealed.current = revealTick;
    showResults(false);
  }, [revealTick, showResults]);

  // The assistant talks about cars without searching (after a resume, say): bring them into view, once per reply.
  const shownFor = useRef(new Set<string>());
  useEffect(() => {
    const c = captions.at(-1);
    if (!c || c.role !== "assistant" || c.id.startsWith("history-") || shownFor.current.has(c.id)) return;
    if (!mentionsCar(c.text, vehicles)) return;
    shownFor.current.add(c.id);
    showResults(true);
  }, [captions, vehicles, showResults]);

  // FOCUS_VEHICLE: scroll the car the assistant is talking about into view (server applies the focus lock).
  useEffect(() => {
    if (!focusedId || focusTick === 0) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    document.getElementById(`tile-${focusedId}`)?.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "center" });
  }, [focusedId, focusTick]);

  if (pending && vehicles.length === 0) return <SkeletonGrid />;

  return (
    <div className="relative" aria-busy={pending}>
      {pending && (
        <div className="pointer-events-none absolute inset-0 z-10 rounded-card shimmer" aria-hidden />
      )}
      {vehicles.length === 0 ? (
        <p className="rounded-card border border-dashed border-line p-10 text-center text-ink-2">
          No cars match those filters. Try removing one, or ask Ava to suggest the closest options.
        </p>
      ) : (
        <ul className="grid grid-cols-1 gap-7 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
          <AnimatePresence mode="popLayout">
            {vehicles.map((v, i) => (
              <VehicleTile
                key={v.id}
                v={v}
                index={i}
                assist={assist}
                highlighted={highlightIds.includes(v.id)}
                focused={focusedId === v.id}
                shortlisted={shortlist.includes(v.id)}
                onOpen={onOpen}
                onToggleShortlist={onToggleShortlist}
              />
            ))}
          </AnimatePresence>
        </ul>
      )}
    </div>
  );
}

export function SkeletonGrid() {
  return (
    <ul className="grid grid-cols-1 gap-7 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4" aria-label="Loading cars">
      {Array.from({ length: 8 }, (_, i) => (
        <li key={i} className="overflow-hidden rounded-card border border-line bg-surface">
          <div className="aspect-[4/3] shimmer bg-surface-2" />
          <div className="space-y-3 p-4">
            <div className="h-5 w-2/3 rounded shimmer bg-surface-2" />
            <div className="h-4 w-1/2 rounded shimmer bg-surface-2" />
          </div>
        </li>
      ))}
    </ul>
  );
}
