"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronDown, Sparkles } from "lucide-react";
import { useState, type ComponentType, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Toggle } from "@/components/ui/toggle";
import { fetchMakes, miles, money } from "@/lib/api";
import type { Filters, SearchView } from "@/lib/protocol";
import { useUI } from "@/stores/ui-store";
import { changeSearch } from "./actions";
import { changedKeys, EMPTY_SEARCH, type FilterKey, type SearchKey } from "./search";

const ANY = "any";
const PILL = "h-11 w-full rounded-lg border border-line bg-surface text-sm normal-case tracking-normal text-ink";

type Option = readonly [value: string, label: string];
const named = (...values: string[]): Option[] => values.map((v) => [v, v === "suv" || v === "mpv" ? v.toUpperCase() : v[0].toUpperCase() + v.slice(1)]);
const BODY = named("hatchback", "suv", "saloon", "estate", "mpv", "coupe", "convertible");
const FUEL = named("petrol", "diesel", "hybrid", "electric");
const GEARBOX = named("manual", "automatic");
const COLOUR = named("black", "white", "grey", "silver", "blue", "red", "green", "yellow", "orange", "brown");
const SORT: readonly Option[] = [["price_asc", "Price: low to high"], ["price_desc", "Price: high to low"], ["mileage_asc", "Lowest mileage"], ["year_desc", "Newest"]];
const YEARS = [2024, 2022, 2020, 2018, 2015];
const MILEAGES = [10_000, 20_000, 30_000, 50_000, 80_000];
const SEATS = [4, 5, 7];

// Non-linear price scale: fine steps for everyday cars, coarse for the sports & luxury range (up to £500k).
const PRICE_STOPS = [0, 5000, 10000, 15000, 20000, 25000, 30000, 35000, 40000, 50000, 60000, 75000, 100000, 150000, 200000, 300000, 500000];
const TOP = PRICE_STOPS.length - 1;
/** Nearest stop to a price (voice can set any figure); null = the open end. */
function stopIndex(v: number | null, open: number): number {
  if (v === null) return open;
  return PRICE_STOPS.reduce((best, s, i) => (Math.abs(s - v) < Math.abs(PRICE_STOPS[best] - v) ? i : best), 0);
}

const useFilter = <K extends FilterKey>(key: K): Filters[K] => useUI((s) => s.search.filters[key]);

function change(key: FilterKey, value: string | number | boolean | string[] | null) {
  const empty = value === null || value === false || (Array.isArray(value) && value.length === 0);
  changeSearch(empty ? { unset: [key] } : { set: { [key]: value } });
}

/** A labelled control; the sparkle says the assistant set it. */
function Field({ label, keys, className = "", children }: { label: string; keys: SearchKey[]; className?: string; children: ReactNode }) {
  const byAssistant = useUI((s) => s.mode === "assist" && keys.some((k) => s.aiChanged.includes(k)));
  return (
    <div role="group" aria-label={label} data-ai={byAssistant || undefined} className={`data-[ai]:[&_button]:border-accent data-[ai]:[&_input]:border-accent flex min-w-0 flex-col gap-2 text-[0.68rem] uppercase tracking-[0.16em] text-ink-3 ${className}`}>
      <span className="flex items-center gap-1">
        {label}
        {byAssistant && (
          <>
            <Sparkles className="h-3 w-3 text-accent" data-testid="by-assistant" aria-hidden />
            <span className="sr-only">Set by the assistant</span>
          </>
        )}
      </span>
      {children}
    </div>
  );
}

function Pick({ label, value, options, onChange, any = "Any" }: { label: string; value: string | null; options: readonly Option[]; onChange: (v: string | null) => void; any?: string }) {
  return (
    <Select value={value ?? ANY} onValueChange={(v) => onChange(v === ANY ? null : v)}>
      <SelectTrigger aria-label={label} className={`${PILL} data-[size=default]:h-11`}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ANY}>{any}</SelectItem>
        {options.map(([v, l]) => (
          <SelectItem key={v} value={v}>{l}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/** A number with preset choices; whatever the assistant set is always one of them. */
function Threshold({ label, field, presets, say }: { label: string; field: "year_min" | "mileage_max" | "seats_min"; presets: number[]; say: (n: number) => string }) {
  const value = useFilter(field);
  const choices = value === null || presets.includes(value) ? presets : [...presets, value].sort((a, b) => a - b);
  return (
    <Field label={label} keys={[field]}>
      <Pick label={label} value={value === null ? null : String(value)} options={choices.map((n) => [String(n), say(n)])} onChange={(v) => change(field, v === null ? null : Number(v))} />
    </Field>
  );
}

function Many({ label, field, chosen, options }: { label: string; field: "body_types" | "fuel" | "makes" | "colours"; chosen: readonly string[]; options: readonly Option[] }) {
  const summary = chosen.length === 0 ? "Any" : chosen.map((v) => options.find(([o]) => o === v)?.[1] ?? v).join(", ");
  return (
    <Field label={label} keys={[field]}>
      <DropdownMenu>
        <DropdownMenuTrigger aria-label={`${label}: ${summary}`} className={`${PILL} flex items-center justify-between gap-2 px-3`}>
          <span className="truncate">{summary}</span>
          <ChevronDown className="h-4 w-4 shrink-0 opacity-50" aria-hidden />
        </DropdownMenuTrigger>
        <DropdownMenuContent className="max-h-72">
          {options.map(([v, l]) => (
            <DropdownMenuCheckboxItem key={v} checked={chosen.includes(v)} onSelect={(e) => e.preventDefault()}
              onCheckedChange={(on) => change(field, on ? [...chosen, v] : chosen.filter((c) => c !== v))}>
              {l}
            </DropdownMenuCheckboxItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </Field>
  );
}

function Switch({ label, field, text, pressed, onChange }: { label: string; field: FilterKey; text: string; pressed: boolean; onChange: (on: boolean) => void }) {
  return (
    <Field label={label} keys={[field]}>
      <Toggle variant="outline" pressed={pressed} onPressedChange={onChange} className={`${PILL} px-4 data-[state=on]:border-accent data-[state=on]:bg-accent data-[state=on]:text-accent-foreground`}>
        {text}
      </Toggle>
    </Field>
  );
}

function Body() {
  return <Many label="Body" field="body_types" chosen={useFilter("body_types")} options={BODY} />;
}
function Fuel() {
  return <Many label="Fuel" field="fuel" chosen={useFilter("fuel")} options={FUEL} />;
}
function Colour() {
  return <Many label="Colour" field="colours" chosen={useFilter("colours")} options={COLOUR} />;
}
function Gearbox() {
  return (
    <Field label="Gearbox" keys={["transmission"]} className="col-span-2 @2xl:col-span-1">
      <Pick label="Gearbox" value={useFilter("transmission")} options={GEARBOX} onChange={(v) => change("transmission", v)} />
    </Field>
  );
}

function Price() {
  const min = useFilter("price_min");
  const max = useFilter("price_max");
  const [drag, setDrag] = useState<number[] | null>(null); // only the released value is a change
  const [lo, hi] = drag ?? [stopIndex(min, 0), stopIndex(max, TOP)];
  const shown = drag ? [lo === 0 ? null : PRICE_STOPS[lo], hi === TOP ? null : PRICE_STOPS[hi]] : [min, max]; // the exact figure
  return (
    <Field label="Price" keys={["price_min", "price_max"]} className="col-span-2 justify-between">
      <span className="font-medium normal-case tracking-normal text-ink" data-testid="price-range">
        {shown[0] === null ? "Any" : money(shown[0])} – {shown[1] === null ? "No limit" : money(shown[1])}
      </span>
      <Slider min={0} max={TOP} step={1} minStepsBetweenThumbs={1} value={[lo, hi]} aria-label="Price range" onValueChange={setDrag}
        onValueCommit={([l, h]) => {
          setDrag(null);
          const set: Partial<Filters> = {};
          const unset: FilterKey[] = [];
          // only the thumb that moved changes, so an exact figure on the other one survives
          if (l !== stopIndex(min, 0)) { if (l === 0) unset.push("price_min"); else set.price_min = PRICE_STOPS[l]; }
          if (h !== stopIndex(max, TOP)) { if (h === TOP) unset.push("price_max"); else set.price_max = PRICE_STOPS[h]; }
          if (unset.length || Object.keys(set).length) changeSearch({ set, unset });
        }}
      />
    </Field>
  );
}

function Year() {
  return <Threshold label="Year" field="year_min" presets={YEARS} say={(n) => `${n} or newer`} />;
}
function Mileage() {
  return <Threshold label="Mileage" field="mileage_max" presets={MILEAGES} say={(n) => `Under ${miles(n)}`} />;
}
function Seats() {
  return <Threshold label="Seats" field="seats_min" presets={SEATS} say={(n) => `${n} or more`} />;
}
function Make() {
  const chosen = useFilter("makes");
  const stocked = useQuery({ queryKey: ["makes"], queryFn: fetchMakes, staleTime: Infinity }).data ?? [];
  // the server title-cases makes ("Bmw"), stock spells them its own way ("BMW"): show and tick the stock spelling
  const spelled = chosen.map((c) => stocked.find((s) => s.toLowerCase() === c.toLowerCase()) ?? c);
  return <Many label="Make" field="makes" chosen={spelled} options={[...new Set([...stocked, ...spelled])].map((m) => [m, m])} />;
}
function Range() {
  const on = useFilter("categories").includes("sports_luxury");
  return <Switch label="Range" field="categories" text="Sports & luxury" pressed={on} onChange={(v) => change("categories", v ? ["sports_luxury"] : [])} />;
}
function Ulez() {
  return <Switch label="Emissions" field="ulez_only" text="ULEZ compliant" pressed={useFilter("ulez_only")} onChange={(v) => change("ulez_only", v)} />;
}

/** Every filter the assistant can set MUST have a control: a new backend filter fails the typecheck here. */
const CONTROLS = {
  body_types: Body,
  fuel: Fuel,
  transmission: Gearbox,
  price_max: Price,
  price_min: null, // the other end of the price slider
  year_min: Year,
  mileage_max: Mileage,
  seats_min: Seats,
  makes: Make,
  colours: Colour,
  categories: Range,
  ulez_only: Ulez,
} satisfies Record<FilterKey, ComponentType | null>;

function Sort() {
  const sort = useUI((s) => s.search.sort);
  return (
    <Field label="Sort" keys={["sort"]}>
      <Pick label="Sort" any="Best match" value={sort === "relevance" ? null : sort} options={SORT} onChange={(v) => changeSearch({ sort: (v ?? "relevance") as SearchView["sort"] })} />
    </Field>
  );
}

function LookingFor() {
  const query = useUI((s) => s.search.query) ?? "";
  return (
    <Field label="Looking for" keys={["query"]} className="col-span-full @2xl:col-span-2 @5xl:col-span-5">
      <form onSubmit={(e) => { e.preventDefault(); (e.currentTarget.elements.namedItem("query") as HTMLInputElement).blur(); }}>
        <Input key={query} name="query" defaultValue={query} maxLength={200} aria-label="Looking for" placeholder="e.g. room for a big dog" className={`${PILL} px-4`}
          onBlur={(e) => {
            const next = e.target.value.trim();
            if (next !== query) changeSearch(next ? { query: next } : { clear_query: true });
          }}
        />
      </form>
    </Field>
  );
}

export function FilterBar() {
  const search = useUI((s) => s.search);
  const total = useUI((s) => s.total);
  const filtered = changedKeys(search, EMPTY_SEARCH).length > 0;

  return (
    <section aria-label="Filters" className="@container space-y-5">
      <div className="grid grid-cols-2 items-stretch gap-x-4 gap-y-5 rounded-card border border-line bg-surface/70 p-5 shadow-[var(--shadow)] @2xl:grid-cols-3 @5xl:grid-cols-6 @5xl:p-7">
        {Object.entries(CONTROLS).map(([key, Control]) => Control && <Control key={key} />)}
        <Sort />
        <LookingFor />
      </div>

      <div id="results" className="flex min-h-9 scroll-mt-4 items-center justify-between gap-3 border-b border-line pb-3">
        <span className="text-sm text-ink-2">
          <strong className="font-display text-2xl text-ink tabular-nums">{total}</strong> cars
        </span>
        {filtered && (
          <Button variant="ghost" size="sm" className="rounded-full" onClick={() => changeSearch({ unset: Object.keys(EMPTY_SEARCH.filters), clear_query: true, sort: "relevance" })}>
            Clear all
          </Button>
        )}
      </div>
    </section>
  );
}
