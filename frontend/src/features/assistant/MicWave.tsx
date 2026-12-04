"use client";

import { useEffect, useRef } from "react";
import WaveSurfer from "wavesurfer.js";
import RecordPlugin from "wavesurfer.js/dist/plugins/record.esm.js";

import { useUI } from "@/stores/ui-store";
import { assistant } from "./controller";

/** Live proof that the mic is capturing: bars drawn from the buyer's own audio (wavesurfer.js, ADR-0040).
 * It only reads the stream of the running call: nothing is recorded, and the tracks are never stopped here. */
export function MicWave() {
  const hearing = useUI((s) => s.hearing);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const stream = assistant.micStream;
    if (!ref.current || !stream) return;
    const record = RecordPlugin.create();
    const wave = WaveSurfer.create({
      container: ref.current,
      height: 36,
      waveColor: getComputedStyle(ref.current).color,
      barWidth: 3,
      barGap: 3,
      barRadius: 3,
      barHeight: 3,
      barMinHeight: 3,
      cursorWidth: 0,
      interact: false,
      plugins: [record],
    });
    const mic = record.renderMicStream(stream);
    return () => {
      mic.onDestroy();
      wave.destroy();
    };
  }, []);

  return (
    <div data-testid="mic-wave" className="mx-4 mt-3 flex items-center gap-3 rounded-card border border-line bg-bg px-4 py-2.5">
      <span className="relative flex h-2.5 w-2.5 shrink-0" aria-hidden>
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-accent opacity-75" />
        <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-accent" />
      </span>
      <span className="eyebrow w-28 shrink-0 whitespace-nowrap !text-ink-2">{hearing ? "Hearing you" : "Mic on"}</span>
      <div ref={ref} className="min-w-0 flex-1 text-brand" aria-hidden />
    </div>
  );
}
