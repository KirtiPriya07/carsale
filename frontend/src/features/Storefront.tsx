"use client";

import { useQuery } from "@tanstack/react-query";
import { Heart, Scale, Sparkles, X } from "lucide-react";
import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import BlurText from "@/components/BlurText";
import CountUp from "@/components/CountUp";
import { Button } from "@/components/ui/button";
import { assistant } from "@/features/assistant/controller";
import { AiNote } from "@/features/assistant/AiNote";
import { cleanReply } from "@/features/assistant/chat-text";
import { AssistantPanel } from "@/features/assistant/AssistantPanel";
import { HeroPill } from "@/features/assistant/HeroPill";
import { acceptSuggestion, dismissSuggestion, openCompare, openDetail, toggleShortlist } from "@/features/catalog/actions";
import { FilterBar } from "@/features/catalog/FilterBar";
import { ScrollNudge } from "@/features/catalog/ScrollNudge";
import { CompareDialog } from "@/features/catalog/overlays/CompareDialog";
import { DetailDialog } from "@/features/catalog/overlays/DetailDialog";
import { GalleryOverlay } from "@/features/catalog/overlays/GalleryOverlay";
import { HandoffDialog, SelectionDialog } from "@/features/catalog/overlays/LeadDialogs";
import { VehicleGrid } from "@/features/catalog/VehicleGrid";
import { fetchVehicles } from "@/lib/api";
import { useUI } from "@/stores/ui-store";

export function Storefront() {
  const { mode, search, vehicles, total, shortlist, suggestion, notice, resumable, sessionId } = useUI();
  const assist = mode !== "browse" && mode !== "degraded" && mode !== "ended";
  const live = assist && sessionId !== null;
  const heroRef = useRef<HTMLElement>(null);
  const [heroVisible, setHeroVisible] = useState(true);

  // Browse mode: the catalogue is a normal REST query. In assist mode the SERVER owns results (UI Protocol).
  const catalog = useQuery({ queryKey: ["vehicles", search], queryFn: () => fetchVehicles(search), enabled: !live });
  useEffect(() => {
    if (catalog.data && !live) {
      useUI.getState().setVehicles(catalog.data.vehicles, catalog.data.total);
    }
  }, [catalog.data, live]);

  // Refresh recovery: restore the screen instantly, offer Resume (ADR-0020).
  useEffect(() => {
    void assistant.restore();
  }, []);

  // "engaged" = the user is scrolling/hovering: the server then won't move their viewport (focus lock).
  useEffect(() => {
    if (!live) return;
    const h = () => assistant.engaged();
    // input events, not "scroll": the assistant's own scrolling must not count as the buyer being busy
    window.addEventListener("wheel", h, { passive: true });
    window.addEventListener("touchmove", h, { passive: true });
    window.addEventListener("pointermove", h, { passive: true });
    return () => {
      window.removeEventListener("wheel", h);
      window.removeEventListener("touchmove", h);
      window.removeEventListener("pointermove", h);
    };
  }, [live]);

  useEffect(() => {
    const el = heroRef.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => setHeroVisible(e.isIntersecting), { threshold: 0.15 });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    if (!notice) return;
    (notice.kind === "ended" || notice.kind === "degraded" ? toast.warning : toast.info)(notice.message);
    useUI.getState().clearNotice();
  }, [notice]);

  return (
    <div id="stage" data-mode={assist ? "assist" : "browse"}>
      <div className={assist ? "lg:pr-[440px]" : ""} style={{ transition: "padding .6s cubic-bezier(.22,1,.36,1)" }}>
        <header className="border-b border-line">
          <div className="mx-auto flex max-w-[1400px] items-center justify-between px-5 py-5 sm:px-8">
            <Link href="/" className="font-display text-xl uppercase !tracking-[0.22em]">
              Ava <span className="text-accent">Motors</span>
            </Link>
            <nav className="flex items-center gap-6" aria-label="Main">
              <a href="#collection" className="eyebrow hidden !text-ink-2 hover:!text-ink sm:inline">The collection</a>
              <span className="inline-flex items-center gap-2 rounded-full border border-line bg-surface px-4 py-2 text-sm text-ink-2">
                <Heart className="h-4 w-4" aria-hidden /> {shortlist.length}
              </span>
            </nav>
          </div>
        </header>

        {(resumable && !assist) && (
          <div role="status" className="mx-auto mb-4 flex max-w-[1400px] flex-wrap items-center gap-3 rounded-2xl border border-accent/40 bg-accent/10 px-5 py-3 text-sm sm:mx-8">
            <Sparkles className="h-4 w-4 text-accent" />
            Your conversation with Ava is saved, and your results are where you left them.
            <Button size="sm" className="rounded-full bg-brand text-brand-ink hover:bg-brand/90" onClick={() => void assistant.resume()}>
              Resume with Ava
            </Button>
            <Button size="sm" variant="ghost" className="rounded-full" onClick={() => void assistant.stop()}>
              End conversation
            </Button>
          </div>
        )}

        <main className="mx-auto max-w-[1400px] px-5 pb-32 sm:px-8">
          <section ref={heroRef} className="mx-auto max-w-4xl pb-16 pt-14 text-center sm:pt-24">
            <p className="eyebrow mb-6 !text-accent">Your personal car specialist</p>
            <BlurText
              text="Find your next car by simply talking to it."
              delay={90}
              animateBy="words"
              direction="top"
              className="font-display justify-center text-5xl leading-[1.02] sm:text-7xl"
            />
            <p className="mx-auto mt-6 max-w-xl text-lg leading-relaxed text-ink-2">
              Browse the usual way, or meet Ava. She searches, compares and shows you cars while you chat, and you can interrupt her any time.
            </p>
            <div className="mx-auto mt-10 max-w-2xl">{!assist && <HeroPill />}</div>
            <p className="eyebrow mt-6">
              <CountUp to={total || 210} duration={1.6} /> cars available
            </p>
          </section>

          <div id="collection" className="scroll-mt-6 space-y-8">
            <FilterBar />
            {catalog.isError && !live ? (
              <div className="rounded-2xl border border-line p-10 text-center text-ink-2" role="alert">
                We couldn&apos;t load the cars. Is the API running?
                <Button variant="outline" className="ml-3 rounded-full" onClick={() => void catalog.refetch()}>Retry</Button>
              </div>
            ) : (
              <VehicleGrid onOpen={openDetail} onToggleShortlist={toggleShortlist} />
            )}
          </div>
        </main>
      </div>

      {!assist && <ScrollNudge />}

      <AssistantPanel />
      <AiNote />

      {/* floating pill so the assistant is one tap away from anywhere in the grid */}
      <AnimatePresence>
        {!assist && !heroVisible && (
          <motion.div initial={{ y: 40, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 40, opacity: 0 }} className="fixed inset-x-4 bottom-5 z-30 mx-auto max-w-xl">
            <HeroPill compact />
          </motion.div>
        )}
      </AnimatePresence>

      {/* conflict rule: the assistant's change was offered, not forced, because the user was busy there */}
      <AnimatePresence>
        {suggestion && (
          <motion.div initial={{ y: 24, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 24, opacity: 0 }} role="status"
            className="fixed bottom-24 left-1/2 z-50 flex -translate-x-1/2 items-center gap-3 rounded-full border border-accent/50 bg-surface px-5 py-3 shadow-[var(--shadow)] lg:left-[calc(50%-205px)]">
            <Sparkles className="h-4 w-4 text-accent" />
            <span className="text-sm">{suggestion.caption ? cleanReply(suggestion.caption, vehicles) : "Ava has something to show you"}</span>
            <Button size="sm" className="rounded-full bg-brand text-brand-ink hover:bg-brand/90" onClick={acceptSuggestion}>Show</Button>
            <button type="button" onClick={dismissSuggestion} aria-label="Dismiss" className="grid h-7 w-7 place-items-center rounded-full hover:bg-surface-2"><X className="h-4 w-4" /></button>
          </motion.div>
        )}
      </AnimatePresence>

      {shortlist.length >= 2 && (
        <button type="button" onClick={() => openCompare(shortlist.slice(0, 3))}
          className="fixed bottom-5 left-5 z-30 inline-flex items-center gap-2 rounded-full border border-line bg-surface px-4 py-2.5 text-sm shadow-[var(--shadow)] hover:scale-105">
          <Scale className="h-4 w-4" /> Compare {Math.min(shortlist.length, 3)} shortlisted
        </button>
      )}

      <DetailDialog />
      <CompareDialog />
      <GalleryOverlay />
      <SelectionDialog />
      <HandoffDialog />
      <span hidden>{vehicles.length}</span>
    </div>
  );
}
