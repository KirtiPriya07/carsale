"use client";

import { ChevronDown } from "lucide-react";
import { AnimatePresence, motion, useMotionValueEvent, useReducedMotion, useScroll } from "motion/react";
import { useState } from "react";

const HIDE_AFTER_PX = 80;

/** Floating invitation to scroll down to the cars. Shown only at the top of the page. */
export function ScrollNudge() {
  const still = useReducedMotion();
  const { scrollY } = useScroll();
  const [atTop, setAtTop] = useState(true);
  useMotionValueEvent(scrollY, "change", (y) => setAtTop(y < HIDE_AFTER_PX));

  return (
    <AnimatePresence>
      {atTop && (
        <motion.div
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0, transition: { delay: 1.2 } }}
          exit={{ opacity: 0, y: 16 }}
          className="pointer-events-none fixed inset-x-0 bottom-6 z-30 flex justify-center"
        >
          <motion.button
            type="button"
            onClick={() => document.getElementById("collection")?.scrollIntoView({ behavior: still ? "auto" : "smooth" })}
            animate={still ? undefined : { y: [0, -7, 0] }}
            transition={{ duration: 1.8, repeat: Infinity, ease: "easeInOut" }}
            className="pointer-events-auto inline-flex items-center gap-3 rounded-full border border-line bg-surface py-2 pl-5 pr-2 text-xs uppercase tracking-[0.16em] text-ink shadow-[var(--shadow)]"
          >
            Explore the cars
            <span className="grid h-8 w-8 place-items-center rounded-full bg-brand text-brand-ink">
              <ChevronDown className="h-4 w-4" aria-hidden />
            </span>
          </motion.button>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
