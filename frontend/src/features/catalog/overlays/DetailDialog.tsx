"use client";

import { LoadState } from "./LoadState";
import { useQuery } from "@tanstack/react-query";
import { Check, Heart, Images, Mic, Scale } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Carousel, type CarouselApi, CarouselContent, CarouselItem, CarouselNext, CarouselPrevious } from "@/components/ui/carousel";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { keepChatFocus } from "./focus";
import { fetchVehicle, miles, money } from "@/lib/api";
import { cn } from "@/lib/utils";
import { assistant } from "@/features/assistant/controller";
import { useUI } from "@/stores/ui-store";
import { closeOverlay, openCompare, openGallery, toggleShortlist } from "../actions";

const title = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

const Fact = ({ k, v }: { k: string; v: string | number | null | undefined }) =>
  v === null || v === undefined || v === "" ? null : (
    <div className="flex items-baseline justify-between gap-3 border-b border-line py-2.5">
      <dt className="eyebrow">{k}</dt>
      <dd className="text-right text-[15px] tabular-nums">{v}</dd>
    </div>
  );

const SECONDARY = "h-11 flex-1 rounded-lg border-line bg-surface";

export function DetailDialog() {
  const { overlay, shortlist, mode, sessionId } = useUI();
  const id = overlay.kind === "detail" ? overlay.ids[0] : undefined;
  const { data: v, isLoading, isError, refetch } = useQuery({ queryKey: ["vehicle", id], queryFn: () => fetchVehicle(id!), enabled: !!id });
  const [api, setApi] = useState<CarouselApi>();
  const [slide, setSlide] = useState(0);
  useEffect(() => {
    if (!api) return;
    const on = () => setSlide(api.selectedScrollSnap());
    on();
    api.on("select", on);
    return () => void api.off("select", on);
  }, [api]);

  const imgs = (v?.images ?? []).filter((i) => i.source !== "placeholder");
  const cur = imgs[slide];
  const other = shortlist.find((s) => s !== id);
  const saved = v ? shortlist.includes(v.short_id) : false;

  return (
    <Dialog open={overlay.kind === "detail"} onOpenChange={(o) => !o && closeOverlay()}>
      <DialogContent onOpenAutoFocus={keepChatFocus} className="max-h-[92dvh] max-w-6xl gap-0 overflow-y-auto rounded-2xl border-line border-t-2 border-t-accent bg-surface p-0 text-ink shadow-2xl sm:max-w-6xl md:overflow-hidden [&>[data-slot=dialog-close]]:rounded-full [&>[data-slot=dialog-close]]:bg-surface [&>[data-slot=dialog-close]]:p-2 [&>[data-slot=dialog-close]]:opacity-100 [&>[data-slot=dialog-close]]:shadow">
        <DialogTitle className="sr-only">{v ? `${v.year} ${v.make} ${v.model}` : "Vehicle details"}</DialogTitle>
        <DialogDescription className="sr-only">Photos, specification and actions for this car</DialogDescription>
        {isLoading || !v ? (
          <LoadState failed={isError && !isLoading} onRetry={() => void refetch()} className="h-96" />
        ) : (
          <div className="grid grid-cols-1 md:h-[min(86dvh,700px)] md:grid-cols-[1.3fr_1fr]">
            <div className="flex min-w-0 flex-col justify-center gap-4 bg-surface-2 p-5 md:p-7">
              <Carousel setApi={setApi} className="w-full">
                <CarouselContent>
                  {imgs.map((i) => (
                    <CarouselItem key={i.url}>
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src={i.url} alt={`${v.make} ${v.model} ${i.kind}`} className="aspect-[4/3] w-full rounded-card object-cover shadow-[var(--shadow)]" />
                    </CarouselItem>
                  ))}
                </CarouselContent>
                {imgs.length > 1 && (
                  <>
                    <CarouselPrevious className="left-3 border-0 bg-surface/90 shadow" />
                    <CarouselNext className="right-3 border-0 bg-surface/90 shadow" />
                  </>
                )}
              </Carousel>
              {imgs.length > 1 && (
                <div className="flex gap-2 overflow-x-auto p-0.5 sm:justify-center">
                  {imgs.map((i, n) => (
                    <button key={i.url} type="button" onClick={() => api?.scrollTo(n)} aria-label={`Show photo ${n + 1}`} aria-current={n === slide}
                      className={cn("w-20 shrink-0 overflow-hidden rounded-lg ring-1 ring-line transition", n === slide ? "ring-2 ring-accent" : "opacity-60 hover:opacity-100")}>
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src={i.url} alt="" className="aspect-[4/3] w-full object-cover" />
                    </button>
                  ))}
                </div>
              )}
              <p className="text-center text-xs text-ink-3">
                Representative image of this model{cur?.author ? ` · Photo: ${cur.author}` : ""}
                {cur?.licence ? ` · ${cur.licence}` : ""}
              </p>
            </div>

            <div className="flex min-h-0 min-w-0 flex-col">
              <div className="min-h-0 flex-1 space-y-7 p-6 md:overflow-y-auto md:p-8">
                <header>
                  <p className="eyebrow pr-8 !text-accent">{v.year} · {v.colour}</p>
                  <h2 className="font-display mt-2 pr-8 text-4xl leading-[1.05]">
                    {v.make} {v.model}
                  </h2>
                  <p className="mt-1.5 text-ink-2">{v.variant}</p>
                  <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-y border-line py-4">
                    <p className="font-display text-4xl leading-none tabular-nums">{money(v.price_gbp)}</p>
                    {v.ulez_compliant && <span className="eyebrow rounded-full border border-line px-3 py-1.5 !text-brand">ULEZ compliant</span>}
                  </div>
                </header>
                <p className="text-[15px] leading-relaxed text-ink-2">{v.description}</p>
                <section>
                  <h3 className="font-display mb-1 text-xl">Specification</h3>
                  <dl className="grid grid-cols-1 gap-x-8 sm:grid-cols-2">
                    <Fact k="Mileage" v={miles(v.mileage)} />
                    <Fact k="Fuel" v={title(v.fuel)} />
                    <Fact k="Gearbox" v={title(v.transmission)} />
                    <Fact k="Power" v={`${v.power_hp} hp`} />
                    <Fact k={v.fuel === "electric" ? "Range" : "Economy"} v={v.fuel === "electric" ? (v.ev_range_mi ? `${v.ev_range_mi} mi` : null) : v.mpg ? `${v.mpg} mpg` : null} />
                    <Fact k="Boot" v={`${v.boot_l} L`} />
                    <Fact k="Seats" v={v.seats} />
                    <Fact k="Doors" v={v.doors} />
                    <Fact k="Insurance" v={`Group ${v.insurance_group}`} />
                  </dl>
                </section>
                {v.features.length > 0 && (
                  <section>
                    <h3 className="font-display mb-3 text-xl">Highlights</h3>
                    <ul className="grid grid-cols-1 gap-x-8 gap-y-2 text-sm text-ink-2 sm:grid-cols-2">
                      {v.features.slice(0, 8).map((f) => (
                        <li key={f} className="flex items-start gap-2">
                          <Check className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden />
                          {f}
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
              </div>

              <div className="space-y-2 border-t border-line bg-bg p-4 md:px-8">
                {mode === "browse" && !sessionId && (
                  <Button className="h-12 w-full rounded-lg bg-brand text-brand-ink hover:bg-brand/90" onClick={() => { closeOverlay(); void assistant.start(); }}>
                    <Mic /> Ask Ava about this car
                  </Button>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" className={SECONDARY} onClick={() => toggleShortlist(v.short_id)}>
                    <Heart className={saved ? "fill-accent text-accent" : ""} />
                    {saved ? "Shortlisted" : "Shortlist"}
                  </Button>
                  <Button variant="outline" className={SECONDARY} onClick={() => openGallery(v.short_id, "interior")}>
                    <Images /> Photos
                  </Button>
                  {other && (
                    <Button variant="outline" className={SECONDARY} onClick={() => openCompare([v.short_id, other])}>
                      <Scale /> Compare with shortlist
                    </Button>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
