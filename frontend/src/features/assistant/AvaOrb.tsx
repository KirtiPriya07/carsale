"use client";

import { motion, useReducedMotion } from "motion/react";

import type { VoiceState } from "@/stores/ui-store";

// seconds per swirl turn and per breath: Ava's state is read from the pace
const PACE: Record<VoiceState, { turn: number; breath: number; swell: number }> = {
  idle: { turn: 14, breath: 4, swell: 1.03 },
  listening: { turn: 10, breath: 3.2, swell: 1.05 },
  thinking: { turn: 2.4, breath: 1.4, swell: 1.04 },
  speaking: { turn: 5, breath: 0.7, swell: 1.12 },
};

const PEARL = "radial-gradient(circle at 50% 48%, #fffefa 0%, #fff3d2 32%, #f6d48c 62%, #e2ac52 84%, #c68d38 100%)";
const SWIRL = "conic-gradient(from 0deg, #ffffff00, #fff7e0, #ffbe8a, #ffffff00, #ffe39a, #fffdf4, #f2b45c, #ffffff00)";
const CORE = "radial-gradient(circle, #ffffff 0%, #fffaeacc 38%, #fff0c800 70%)";
const GLINT = "radial-gradient(ellipse at 50% 40%, #ffffff 0%, #ffffff00 70%)";
const HALO = "radial-gradient(circle, #f3c66e99 35%, #f3c66e00 70%)";

/** Ava's presence: a pearl of warm light that is brightest at its heart. Decoration only; the words carry the state. */
export function AvaOrb({ voice, live }: { voice: VoiceState; live: boolean }) {
  const still = useReducedMotion() || !live;
  const { turn, breath, swell } = PACE[voice];
  const loop = (duration: number) => ({ duration, repeat: Infinity, ease: "easeInOut" as const });

  return (
    <div className={`relative h-full w-full transition ${live ? "" : "opacity-60 saturate-50"}`} aria-hidden data-testid="ava-orb">
      <motion.span className="absolute -inset-2 rounded-full" style={{ background: HALO }}
        animate={still ? undefined : { scale: [0.95, swell + 0.08, 0.95], opacity: [0.55, 1, 0.55] }} transition={loop(breath)} />
      {!still && voice === "speaking" &&
        [0, 0.6].map((delay) => (
          <motion.span key={delay} className="absolute inset-1 rounded-full border border-accent/60"
            initial={{ scale: 1, opacity: 0 }} animate={{ scale: [1, 1.45], opacity: [0.8, 0] }}
            transition={{ duration: 1.2, delay, repeat: Infinity, ease: "easeOut" }} />
        ))}
      <motion.span className="absolute inset-1 overflow-hidden rounded-full shadow-[0_6px_16px_-6px_rgba(169,127,53,0.65)]"
        style={{ background: PEARL }} animate={still ? undefined : { scale: [1, swell, 1] }} transition={loop(breath)}>
        <motion.span className="absolute -inset-1/4 mix-blend-soft-light blur-[5px]" style={{ background: SWIRL }}
          animate={still ? undefined : { rotate: 360 }} transition={{ duration: turn, repeat: Infinity, ease: "linear" }} />
        <motion.span className="absolute -inset-1/4 opacity-50 blur-[7px]" style={{ background: SWIRL }}
          animate={still ? undefined : { rotate: -360 }} transition={{ duration: turn * 1.7, repeat: Infinity, ease: "linear" }} />
        <motion.span className="absolute inset-[18%] rounded-full" style={{ background: CORE }}
          animate={still ? undefined : { scale: [0.9, 1.2, 0.9], opacity: [0.8, 1, 0.8] }} transition={loop(breath)} />
        <span className="absolute left-[18%] top-[8%] h-[28%] w-[46%] -rotate-[24deg] rounded-full" style={{ background: GLINT }} />
        <span className="absolute inset-0 rounded-full shadow-[inset_0_0_0_1px_rgba(255,255,255,0.7),inset_0_-5px_10px_rgba(169,100,30,0.25)]" />
      </motion.span>
    </div>
  );
}
