"use client";

import { ArrowUp, Mic } from "lucide-react";
import { useEffect, useState } from "react";

import { useUI } from "@/stores/ui-store";
import { assistant } from "./controller";

/** Start the assistant and (optionally) send the typed first message once the session is live. */
export async function startAssistant(firstMessage?: string) {
  await assistant.start();
  if (!firstMessage) return;
  const ok = await new Promise<boolean>((resolve) => {
    if (useUI.getState().mode === "assist") return resolve(true);
    const t = setTimeout(() => {
      unsub();
      resolve(false);
    }, 15_000);
    const unsub = useUI.subscribe((s) => {
      if (s.mode !== "assist") return;
      clearTimeout(t);
      unsub();
      resolve(true);
    });
  });
  if (ok) void assistant.send(firstMessage);
}

/** The chat pill: type OR tap the mic. Looks like a normal search box until the assistant is activated. */
export function HeroPill({ compact = false }: { compact?: boolean }) {
  const [text, setText] = useState("");
  const mode = useUI((s) => s.mode);
  const busy = mode === "connecting";
  const warm = () => assistant.warmUp();
  useEffect(() => {
    const t = setTimeout(() => assistant.prefetch(), 2000); // after the page has settled
    return () => clearTimeout(t);
  }, []);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void startAssistant(text.trim() || undefined);
        setText("");
      }}
      className="flex w-full items-center gap-2 rounded-full border border-line bg-surface p-2 pl-6 shadow-[var(--shadow)]"
    >
      <input
        value={text}
        onChange={(e) => setText(e.target.value)}
        onFocus={warm}
        maxLength={500}
        placeholder={compact ? "Ask Ava anything…" : "Try “SUV under £25k”"}
        aria-label="Describe the car you want"
        className="h-11 min-w-0 flex-1 bg-transparent text-[15px] outline-none placeholder:text-ink-3"
      />
      {text.trim() && (
        <button type="submit" disabled={busy} className="grid h-11 w-11 place-items-center rounded-full bg-ink text-bg transition hover:scale-105" aria-label="Send to Ava">
          <ArrowUp className="h-5 w-5" />
        </button>
      )}
      <button
        type="button"
        disabled={busy}
        onClick={() => void startAssistant()}
        onPointerEnter={warm}
        onFocus={warm}
        className="inline-flex h-11 items-center gap-2 rounded-full bg-brand px-5 text-sm font-medium text-brand-ink transition hover:scale-[1.03] disabled:opacity-60"
        aria-label="Talk to Ava"
      >
        <Mic className="h-4 w-4" />
        {busy ? "Connecting…" : "Talk to Ava"}
      </button>
    </form>
  );
}
