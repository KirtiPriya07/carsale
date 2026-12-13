"use client";

/** The wait, made into a small toy: tap the car to hop and beep, catch the stars drifting over the road. */
import { Star } from "lucide-react";
import { AnimatePresence, motion, useAnimationControls } from "motion/react";
import { useState } from "react";

import { Button } from "@/components/ui/button";

const LINES = [
  "Unlocking the showroom…",
  "Polishing the headlights…",
  "Parking 242 cars in neat rows…",
  "Ava is putting the kettle on…",
  "Checking the tyre pressures…",
  "Nearly there, finding the keys…",
];
const LINE_SECONDS = 6;
const TYPICAL_WAKE_S = 45; // time constant of the progress bar: it slows as it goes and never claims to be done
const STARS = [
  { left: "12%", top: "18%" },
  { left: "34%", top: "6%" },
  { left: "63%", top: "14%" },
  { left: "84%", top: "28%" },
];

export function WakeScreen({ seconds, ready, slow, onSkip }: { seconds: number; ready: boolean; slow: boolean; onSkip: () => void }) {
  const car = useAnimationControls();
  const [beeps, setBeeps] = useState(0);
  const [caught, setCaught] = useState(0);
  const [hidden, setHidden] = useState<number[]>([]);
  const progress = ready ? 100 : Math.round(95 * (1 - Math.exp(-seconds / TYPICAL_WAKE_S)));

  const hop = () => {
    setBeeps((n) => n + 1);
    void car.start({ y: [0, -46, 0, -10, 0], rotate: [0, -6, 3, 0, 0] }, { duration: 0.7, ease: "easeOut" });
  };
  const grab = (i: number) => {
    setCaught((n) => n + 1);
    setHidden((h) => [...h, i]);
    setTimeout(() => setHidden((h) => h.filter((x) => x !== i)), 1600);
  };

  return (
    <main className="wake fixed inset-0 z-50 flex flex-col items-center justify-center overflow-y-auto bg-bg px-6 py-8 text-center">
      <p className="eyebrow">Ava Motors</p>
      <h1 className="font-display mt-3 text-3xl sm:text-4xl">{ready ? "Doors open!" : "Waking up the showroom"}</h1>
      <p className="mt-3 max-w-md text-ink-2" role="status">
        {slow ? "This is taking longer than usual." : LINES[Math.floor(seconds / LINE_SECONDS) % LINES.length]}
      </p>

      <div className="relative mt-8 h-56 w-full max-w-xl">
        {STARS.map((s, i) => (
          <AnimatePresence key={i}>
            {!hidden.includes(i) && (
              <motion.button
                type="button"
                aria-label="Catch the star"
                onClick={() => grab(i)}
                className="wake-bob absolute grid h-11 w-11 place-items-center text-accent"
                style={{ ...s, animationDelay: `${i * 0.35}s` }}
                initial={{ scale: 0 }}
                animate={{ scale: 1 }}
                exit={{ scale: 2.2, opacity: 0, rotate: 140 }}
              >
                <Star className="h-6 w-6 fill-current" aria-hidden />
              </motion.button>
            )}
          </AnimatePresence>
        ))}

        <motion.button
          type="button"
          onClick={hop}
          animate={car}
          whileHover={{ scale: 1.05 }}
          aria-label="Beep the car"
          className="absolute bottom-[18px] left-1/2 -ml-[104px] w-52"
        >
          <AnimatePresence>
            {beeps > 0 && (
              <motion.span
                key={beeps}
                aria-hidden
                className="font-display absolute -top-6 right-0 text-lg text-brand"
                initial={{ opacity: 1, y: 0 }}
                animate={{ opacity: 0, y: -24 }}
                transition={{ duration: 0.9 }}
              >
                beep beep!
              </motion.span>
            )}
          </AnimatePresence>
          <Car />
        </motion.button>
        <div className="wake-road absolute inset-x-0 bottom-3 h-3 rounded-full" aria-hidden />
      </div>

      <div
        className="mt-4 h-2 w-full max-w-sm overflow-hidden rounded-full bg-surface-2"
        role="progressbar"
        aria-label="Waking the server"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progress}
      >
        <div className="h-full rounded-full bg-brand transition-[width] duration-1000 ease-linear" style={{ width: `${progress}%` }} />
      </div>
      <p className="mt-3 text-sm text-ink-3">
        The first visit can take a minute or two. Tap the car, catch the stars
        {caught > 0 && <span className="text-accent"> · {caught} caught</span>}
      </p>

      {slow && (
        <div className="mt-5 flex gap-3">
          <Button className="rounded-full bg-brand text-brand-ink hover:bg-brand/90" onClick={() => location.reload()}>
            Try again
          </Button>
          <Button variant="ghost" className="rounded-full" onClick={onSkip}>
            Look around anyway
          </Button>
        </div>
      )}
    </main>
  );
}

// Cartoon side view, facing right. Ground at y=123; equal wheels, placed symmetrically, inside arches of one radius.
const WHEELS = [64, 176];
const OUTLINE = { stroke: "var(--ink)", strokeWidth: 3.5, strokeLinejoin: "round", strokeLinecap: "round" } as const;

function Car() {
  return (
    <svg viewBox="0 0 240 128" className="w-full overflow-visible" aria-hidden>
      {/* body: short tail, domed cabin, long rounded bonnet, two wheel arches */}
      <path
        d="M16 94V72q0-10 14-13C42 28 66 16 108 16c36 0 56 14 68 42l30 5q20 4 20 22v9q0 8-10 8h-14a26 26 0 0 0-52 0H90a26 26 0 0 0-52 0H26q-10 0-10-8Z"
        fill="var(--brand)"
        {...OUTLINE}
      />
      <path d="M46 57c7-21 24-31 52-31v31ZM108 26c28 0 44 10 54 31h-54Z" fill="#cfe7ee" {...OUTLINE} />
      <path d="M54 50q7-13 22-18M116 33q14 1 24 9" fill="none" stroke="#ffffff" strokeWidth="4" strokeLinecap="round" />
      {/* door, handle, wing mirror */}
      <path d="M103 62v34h46q12-12 13-34" fill="none" {...OUTLINE} strokeWidth="2.5" />
      <rect x="111" y="68" width="15" height="6" rx="3" fill="var(--surface)" {...OUTLINE} strokeWidth="2" />
      <path d="M164 60q0-12 11-11 9 2 5 13Z" fill="var(--brand)" {...OUTLINE} strokeWidth="3" />
      {/* lights and bumpers */}
      <ellipse cx="217" cy="78" rx="6.5" ry="8.5" fill="#f6c453" {...OUTLINE} strokeWidth="3" />
      <rect x="16" y="68" width="9" height="15" rx="3" fill="#d9574a" {...OUTLINE} strokeWidth="3" />
      <rect x="208" y="91" width="25" height="11" rx="5.5" fill="var(--surface-2)" {...OUTLINE} />
      <rect x="9" y="91" width="25" height="11" rx="5.5" fill="var(--surface-2)" {...OUTLINE} />
      {WHEELS.map((x) => (
        <g key={x} className="wake-wheel" style={{ transformOrigin: `${x}px 101px` }}>
          <circle cx={x} cy="101" r="21" fill="var(--ink)" />
          <circle cx={x} cy="101" r="11" fill="var(--surface-2)" />
          <path d={`M${x} 92v18M${x - 9} 101h18`} stroke="var(--ink-3)" strokeWidth="3" />
          <circle cx={x} cy="101" r="4" fill="var(--ink)" />
        </g>
      ))}
    </svg>
  );
}
