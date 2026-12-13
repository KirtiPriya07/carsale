/**
 * The search as the controls show it (ADR-0039). The types are generated from the backend's models; this file only
 * mirrors `SearchState.apply` so a control responds before the server has answered.
 */
import type { SearchDelta } from "@/lib/generated/ClientMessage";
import type { Filters, SearchView } from "@/lib/protocol";

export type { SearchDelta } from "@/lib/generated/ClientMessage";
export type FilterKey = keyof Filters;
export type SearchKey = FilterKey | "query" | "sort";

export const EMPTY_SEARCH: SearchView = {
  filters: { body_types: [], categories: [], colours: [], fuel: [], makes: [], mileage_max: null, price_max: null, price_min: null, seats_min: null, transmission: null, ulez_only: false, year_min: null },
  query: null,
  sort: "relevance",
};

export function applyDelta(current: SearchView, d: SearchDelta): SearchView {
  const s = d.clear_all ? EMPTY_SEARCH : current;
  const cleared = Object.fromEntries((d.unset ?? []).map((k) => [k, EMPTY_SEARCH.filters[k as FilterKey]]));
  return {
    filters: { ...s.filters, ...cleared, ...d.set } as SearchView["filters"],
    query: d.clear_query ? null : d.query?.trim() || s.query,
    sort: d.sort ?? s.sort,
  };
}

/** The change that makes any search equal to `s`. */
export function replaceWith(s: SearchView): SearchDelta {
  return { set: s.filters, query: s.query, clear_query: !s.query, sort: s.sort };
}

export function touchedKeys(d: SearchDelta): SearchKey[] {
  const keys = [...Object.keys(d.set ?? {}), ...(d.unset ?? [])] as SearchKey[];
  if (d.clear_all) keys.push(...(Object.keys(EMPTY_SEARCH.filters) as SearchKey[]), "query", "sort");
  if (d.query || d.clear_query) keys.push("query");
  if (d.sort) keys.push("sort");
  return keys;
}

export function changedKeys(a: SearchView, b: SearchView): SearchKey[] {
  const differs = (x: unknown, y: unknown) => JSON.stringify(x) !== JSON.stringify(y);
  const keys: SearchKey[] = (Object.keys(EMPTY_SEARCH.filters) as FilterKey[]).filter((k) => differs(a.filters[k], b.filters[k]));
  if (differs(a.query, b.query)) keys.push("query");
  if (a.sort !== b.sort) keys.push("sort");
  return keys;
}
