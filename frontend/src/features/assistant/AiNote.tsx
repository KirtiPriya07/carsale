"use client";

/**
 * Every change the assistant makes is said once, in words: visibly here, and politely to screen readers. This is the
 * only live region for screen changes, so a burst of updates is announced once, not per fragment.
 */
import { Sparkles } from "lucide-react";
import { useEffect, useState } from "react";

import { useUI } from "@/stores/ui-store";
import { cleanReply } from "./chat-text";

const SETTLE_MS = 600;

export function AiNote() {
  const change = useUI((s) => s.change);
  const vehicles = useUI((s) => s.vehicles);
  const caption = change ? cleanReply(change.caption.replace("✦ ", ""), vehicles) : "";
  const [spoken, setSpoken] = useState("");
  useEffect(() => {
    if (!change) return;
    const t = setTimeout(() => setSpoken(["Ava:", caption, ...change.relaxed].join(" ")), SETTLE_MS);
    return () => clearTimeout(t);
  }, [change, caption]);

  return (
    <>
      <span className="sr-only" role="status" aria-live="polite">{spoken}</span>
      {change && (
        <div data-testid="ai-note" aria-hidden className="pointer-events-none fixed left-1/2 top-[4.5rem] z-[60] w-max max-w-[92vw] -translate-x-1/2 rounded-2xl border border-accent/50 bg-surface px-4 py-2 text-center text-sm shadow-[var(--shadow)] lg:left-[calc(50%-205px)]">
          <p className="flex items-center justify-center gap-2">
            <Sparkles className="h-3.5 w-3.5 text-accent" />
            {caption}
          </p>
          {change.relaxed.length > 0 && <p className="mt-0.5 text-xs text-ink-2">Closest matches: {change.relaxed.join("; ")}</p>}
        </div>
      )}
    </>
  );
}
