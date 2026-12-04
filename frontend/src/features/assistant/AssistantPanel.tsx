"use client";

import { Hand, Loader2, Mic, MicOff, Send, Square } from "lucide-react";
import dynamic from "next/dynamic";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { controlOf, useUI, type Control } from "@/stores/ui-store";
import { activityLabel } from "./activity";
import { AvaOrb } from "./AvaOrb";
import { cleanReply } from "./chat-text";
import { assistant } from "./controller";

// wavesurfer.js touches window: client-only, loaded when the mic is first turned on.
const MicWave = dynamic(() => import("./MicWave").then((m) => m.MicWave), { ssr: false });

const STATUS: Record<string, string> = {
  connecting: "Connecting…",
  reconnecting: "Reconnecting…",
  degraded: "Voice connection lost",
  ended: "Session ended",
};
const VOICE_LABEL = { idle: "Ready", listening: "Listening", thinking: "Thinking", speaking: "Speaking" } as const;
const CONTROL_LABEL: Record<Control, string> = {
  browsing: "You're browsing",
  ai_driving: "✦ Ava is steering",
  co_pilot: "You're browsing · Ava is listening",
};

/** Hover/focus description for an icon button. The span keeps it working while the button is disabled. */
function Hint({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex shrink-0">{children}</span>
      </TooltipTrigger>
      <TooltipContent side="top" sideOffset={6} className="bg-bg font-medium text-ink shadow-lg [&_svg]:bg-bg [&_svg]:fill-bg">{label}</TooltipContent>
    </Tooltip>
  );
}

export function ControlBadge() {
  const mode = useUI((s) => s.mode);
  const driver = useUI((s) => s.driver);
  const driverAt = useUI((s) => s.driverAt);
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const c = controlOf({ mode, driver, driverAt });
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs",
        c === "ai_driving" ? "border-accent bg-accent/10 text-accent" : "border-line text-ink-3",
      )}
    >
      {CONTROL_LABEL[c]}
    </span>
  );
}

export function AssistantPanel() {
  const { mode, voice, captions, micMuted, activity, hearing, vehicles } = useUI();
  const [text, setText] = useState("");
  useEffect(() => {
    useUI.setState({ composing: text.trim().length > 0 });
  }, [text]);
  const endRef = useRef<HTMLDivElement>(null);
  const visible = mode !== "browse";
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [captions]);
  if (!visible) return null;

  const lastAssistant = [...captions].reverse().find((c) => c.role === "assistant");
  const speaking = voice === "speaking" && !micMuted;
  const live = mode === "assist";
  const status = STATUS[mode] ?? (activity ? activityLabel(activity.name) : micMuted ? (voice === "thinking" ? "Typing a reply" : "Text chat") : VOICE_LABEL[voice]);

  return (
    <aside
      aria-label="Assistant"
      className={cn(
        "fixed z-40 flex flex-col overflow-hidden border border-line bg-surface shadow-[0_30px_80px_-30px_rgba(20,26,24,0.35)]",
        "inset-x-3 bottom-3 h-[58dvh] rounded-2xl",
        "lg:inset-x-auto lg:bottom-4 lg:right-4 lg:top-4 lg:h-auto lg:w-[410px]",
      )}
    >
      <header className="flex items-center gap-4 border-b border-line border-t-2 border-t-accent px-5 py-4">
        {/* The orb shows what Ava is doing: breathing = listening, fast swirl = thinking, ripples = speaking */}
        <div className="relative h-16 w-16 shrink-0" aria-hidden={mode !== "connecting"}>
          <AvaOrb voice={speaking ? "speaking" : voice === "speaking" ? "idle" : voice} live={live || mode === "connecting"} />
          {mode === "connecting" && (
            <Loader2 className="absolute inset-0 m-auto h-5 w-5 animate-spin text-ink" aria-label="Connecting" />
          )}
        </div>
        <div className="min-w-0 flex-1">
          <p className="font-display text-2xl leading-none">Ava</p>
          <p className="mt-1 text-xs text-ink-3">AI car specialist · {status}</p>
          <div className="mt-1.5">
            <ControlBadge />
          </div>
        </div>
      </header>

      {/* written replies are read out once, when complete; spoken ones are already audible */}
      <span className="sr-only" aria-live="polite">{micMuted && lastAssistant?.final ? cleanReply(lastAssistant.text, vehicles) : ""}</span>

      <ScrollArea className="min-h-0 flex-1">
        {captions.length === 0 && live && (
          <p className="font-display px-10 py-14 text-center text-lg leading-relaxed text-ink-2">{micMuted ? "Type below to chat." : "Say hello, or tell me what you're looking for."}</p>
        )}
        <ul className="space-y-4 p-5 text-sm leading-relaxed">
          {captions.map((c) => (
            <li key={c.id} className={cn("w-fit max-w-[88%] whitespace-pre-wrap break-words px-4 py-2.5", c.role === "user" ? "ml-auto rounded-2xl rounded-br-sm bg-brand text-brand-ink" : "rounded-2xl rounded-bl-sm border border-line bg-bg text-ink", !c.final && "opacity-80")}>
              {c.role === "assistant" ? cleanReply(c.text, vehicles) : c.text}
              {c.unheard && <s className="ml-1 opacity-60" title="Not heard: you spoke over this (estimate)">{cleanReply(c.unheard, vehicles)}</s>}
            </li>
          ))}
        </ul>
        <div ref={endRef} />
      </ScrollArea>

      {live && micMuted && (
        <div role="note" className="mx-4 mt-3 flex items-center justify-between gap-3 rounded-card border border-line bg-bg px-4 py-2.5 text-xs text-ink-2">
          <span>You&apos;re chatting by text. Unmute to make it a voice conversation.</span>
          <Button type="button" size="sm" className="shrink-0 rounded-full bg-brand text-brand-ink hover:bg-brand/90" onClick={() => void assistant.setMuted(false)}>
            <Mic /> Use voice
          </Button>
        </div>
      )}

      {live && !micMuted && <MicWave />}

      <TooltipProvider delayDuration={200} disableHoverableContent>
        <form
          className="mt-3 flex items-center gap-2 border-t border-line p-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (live && text.trim()) {
              void assistant.send(text);
              setText("");
            }
          }}
        >
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={500}
            disabled={!live}
            placeholder={micMuted ? "Type to Ava…" : "Or type to Ava…"}
            aria-label="Message to Ava"
            className="h-11 min-w-0 flex-1 rounded-full border border-line bg-bg px-4 text-sm outline-none placeholder:text-ink-3 focus-visible:ring-2 focus-visible:ring-brand"
          />
          <Hint label="Send message">
            <Button type="submit" size="icon" disabled={!live || !text.trim()} className="h-11 w-11 rounded-full bg-brand text-brand-ink hover:bg-brand/90" aria-label="Send">
              <Send />
            </Button>
          </Hint>
          <Hint label={micMuted ? "Unmute microphone" : "Mute microphone"}>
            <Button
              type="button"
              size="icon"
              variant="outline"
              disabled={!live}
              aria-pressed={micMuted}
              className={cn("h-11 w-11 rounded-full", !micMuted && "bg-brand text-brand-ink hover:bg-brand/90 hover:text-brand-ink", hearing && "ring-4 ring-accent/40")}
              onClick={() => void assistant.setMuted(!micMuted)}
              aria-label={micMuted ? "Unmute microphone" : "Mute microphone"}
            >
              {micMuted ? <MicOff /> : <Mic />}
            </Button>
          </Hint>
          {speaking && (
            <Hint label="Stop Ava talking">
              <Button type="button" size="icon" variant="outline" className="h-11 w-11 rounded-full" onClick={() => assistant.interrupt()} aria-label="Stop Ava talking">
                <Hand />
              </Button>
            </Hint>
          )}
          <Hint label="End conversation and keep browsing">
            <Button type="button" size="icon" variant="outline" className="h-11 w-11 rounded-full" onClick={() => void assistant.stop()} aria-label="End assistant, keep browsing">
              <Square />
            </Button>
          </Hint>
        </form>
      </TooltipProvider>
    </aside>
  );
}
