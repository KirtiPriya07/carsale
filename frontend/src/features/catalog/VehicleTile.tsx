"use client";

import { Heart, Sparkles } from "lucide-react";
import { motion } from "motion/react";
import type { CSSProperties } from "react";

import SpotlightCard from "@/components/SpotlightCard";
import { cn } from "@/lib/utils";
import { miles, money } from "@/lib/api";
import type { VehicleCard } from "@/lib/protocol";

interface Props {
  v: VehicleCard;
  index: number;
  highlighted: boolean;
  focused: boolean;
  shortlisted: boolean;
  assist: boolean;
  onOpen: (id: string) => void;
  onToggleShortlist: (id: string) => void;
}

/** One car. Reasons ("why it fits") are code-computed on the server and only shown when the assistant supplied them. */
export function VehicleTile({ v, index, highlighted, focused, shortlisted, assist, onOpen, onToggleShortlist }: Props) {
  const unavailable = v.status !== "available";
  return (
    <motion.li
      layout="position"
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, scale: 0.97 }}
      transition={{ type: "spring", stiffness: 380, damping: 34, delay: Math.min(index, 12) * 0.03 }}
      id={`tile-${v.id}`}
      className="list-none"
    >
      <SpotlightCard
        theme="light"
        spotlightColor="rgba(169,127,53,0.16)"
        // React Bits applies p-8 / rounded-3xl / its own surface colour: override with our tokens (important + CSS vars)
        style={{ "--spotlight-card-surface": "var(--surface)", "--spotlight-card-border": "var(--line)", "--spotlight-card-shadow": "var(--shadow)" } as CSSProperties}
        className={cn(
          "group relative !rounded-card !p-0 text-ink",
          highlighted && "tile-highlight",
          focused && "ring-2 ring-accent",
        )}
      >
        <button
          type="button"
          onClick={() => onOpen(v.id)}
          className="block w-full text-left"
          aria-label={`${v.year} ${v.make} ${v.model}, ${money(v.price_gbp)}. Open details`}
        >
          <div className="relative aspect-[4/3] overflow-hidden bg-surface-2">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={v.image}
              alt={`${v.make} ${v.model} (representative image)`}
              loading="lazy"
              className="h-full w-full object-cover transition-transform duration-700 group-hover:scale-[1.04]"
            />
            {unavailable && (
              <span className="absolute left-3 top-3 rounded-full bg-ink px-3 py-1 text-xs font-medium uppercase tracking-wide text-bg">
                {v.status}
              </span>
            )}
          </div>
          <div className="space-y-3 p-5">
            <div>
              <p className="eyebrow">{v.year} · {v.colour}</p>
              <h3 className="font-display mt-1.5 text-xl leading-tight">
                {v.make} {v.model}
              </h3>
              <p className="mt-1 line-clamp-1 text-sm text-ink-2">{v.variant}</p>
            </div>
            <div className="flex items-end justify-between gap-3 border-t border-line pt-3">
              <p className="text-xs text-ink-3">
                {miles(v.mileage)} · <span className="capitalize">{v.fuel}</span> · <span className="capitalize">{v.transmission}</span>
              </p>
              <p className="font-display text-2xl leading-none tabular-nums">{money(v.price_gbp)}</p>
            </div>
            {assist && v.reasons.length > 0 && (
              <ul className="flex flex-wrap gap-1.5 pt-1" aria-label="Why this car fits">
                {v.reasons.slice(0, 3).map((r) => (
                  <li key={r} className="inline-flex items-center gap-1 rounded-full bg-accent/15 px-2.5 py-1 text-xs text-ink">
                    <Sparkles className="h-3 w-3 text-accent" aria-hidden />
                    {r}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </button>
        <button
          type="button"
          onClick={() => onToggleShortlist(v.id)}
          aria-pressed={shortlisted}
          aria-label={shortlisted ? `Remove ${v.make} ${v.model} from shortlist` : `Add ${v.make} ${v.model} to shortlist`}
          className="absolute right-3 top-3 grid h-9 w-9 place-items-center rounded-full bg-surface/90 text-ink shadow backdrop-blur transition hover:scale-110"
        >
          <Heart className={cn("h-4 w-4", shortlisted && "fill-accent text-accent")} />
        </button>
      </SpotlightCard>
    </motion.li>
  );
}
