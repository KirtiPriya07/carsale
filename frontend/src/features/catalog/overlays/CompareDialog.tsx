"use client";

import { LoadState } from "./LoadState";
import { useQueries } from "@tanstack/react-query";
import { Heart, Sparkles } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { keepChatFocus } from "./focus";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fetchVehicle, money, type VehicleDetail } from "@/lib/api";
import { useUI } from "@/stores/ui-store";
import { closeOverlay, toggleShortlist } from "../actions";

type Row = { label: string; values: string[]; best_index?: number | null };

/** Fallback rows if the compare was opened manually (the server computes rows for assistant-opened compares). */
function localRows(vs: VehicleDetail[]): Row[] {
  const best = (get: (v: VehicleDetail) => number, low: boolean) => {
    const nums = vs.map(get);
    const t = low ? Math.min(...nums) : Math.max(...nums);
    const hits = nums.filter((n) => n === t).length;
    return hits === 1 ? nums.indexOf(t) : null;
  };
  return [
    { label: "Price", values: vs.map((v) => money(v.price_gbp)), best_index: best((v) => v.price_gbp, true) },
    { label: "Year", values: vs.map((v) => String(v.year)), best_index: best((v) => v.year, false) },
    { label: "Mileage", values: vs.map((v) => `${v.mileage.toLocaleString("en-GB")} mi`), best_index: best((v) => v.mileage, true) },
    { label: "Fuel", values: vs.map((v) => v.fuel) },
    { label: "Gearbox", values: vs.map((v) => v.transmission) },
    { label: "Power", values: vs.map((v) => `${v.power_hp} hp`), best_index: best((v) => v.power_hp, false) },
    { label: "Boot", values: vs.map((v) => `${v.boot_l} L`), best_index: best((v) => v.boot_l, false) },
    { label: "Seats", values: vs.map((v) => String(v.seats)), best_index: best((v) => v.seats, false) },
  ];
}

export function CompareDialog() {
  const overlay = useUI((s) => s.overlay);
  const shortlist = useUI((s) => s.shortlist);
  const open = overlay.kind === "compare";
  const ids = open ? overlay.ids : [];
  const results = useQueries({ queries: ids.map((id) => ({ queryKey: ["vehicle", id], queryFn: () => fetchVehicle(id) })) });
  const vs = results.map((r) => r.data).filter((d): d is VehicleDetail => !!d);
  const ready = vs.length === ids.length && ids.length >= 2;
  const rows: Row[] = overlay.rows && overlay.rows.length ? overlay.rows : ready ? localRows(vs) : [];

  return (
    <Dialog open={open} onOpenChange={(o) => !o && closeOverlay()}>
      <DialogContent onOpenAutoFocus={keepChatFocus} className="max-h-[92dvh] max-w-5xl overflow-y-auto rounded-[22px] border-line bg-bg p-6 text-ink sm:max-w-5xl">
        <DialogTitle className="font-display text-2xl">Side by side</DialogTitle>
        <DialogDescription className="text-ink-2">
          <Sparkles className="mr-1 inline h-3.5 w-3.5 text-accent" aria-hidden />
          Best value in each row is highlighted. Differences are computed from our stock data.
        </DialogDescription>
        {!ready ? (
          <LoadState failed={results.some((r) => r.isError)} onRetry={() => results.forEach((r) => void r.refetch())} className="h-60" />
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="border-line hover:bg-transparent">
                <TableHead className="w-32" />
                {vs.map((v) => (
                  <TableHead key={v.short_id} className="align-bottom">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={v.images.find((i) => i.kind === "exterior")?.url} alt="" className="mb-2 aspect-[4/3] w-full rounded-xl object-cover" />
                    <div className="font-display text-lg text-ink">
                      {v.make} {v.model}
                    </div>
                    <div className="text-xs font-normal text-ink-3">{v.variant}</div>
                    <Button variant="outline" size="sm" className="my-2 rounded-full border-line bg-surface" aria-pressed={shortlist.includes(v.short_id)} aria-label={`Shortlist ${v.make} ${v.model}`} onClick={() => toggleShortlist(v.short_id)}>
                      <Heart className={shortlist.includes(v.short_id) ? "fill-accent text-accent" : ""} aria-hidden />
                      {shortlist.includes(v.short_id) ? "Shortlisted" : "Shortlist"}
                    </Button>
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.label} className="border-line">
                  <TableCell className="text-xs uppercase tracking-wide text-ink-3">{r.label}</TableCell>
                  {r.values.map((val, i) => (
                    <TableCell key={i} className={r.best_index === i ? "font-semibold text-ink" : "text-ink-2"}>
                      <span className={r.best_index === i ? "rounded-md bg-accent/20 px-2 py-0.5" : ""}>
                        {r.best_index === i && <Sparkles className="mr-1 inline h-3 w-3 text-accent" aria-label="best" />}
                        {val}
                      </span>
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </DialogContent>
    </Dialog>
  );
}
