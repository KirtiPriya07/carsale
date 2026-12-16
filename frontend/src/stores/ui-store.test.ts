import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EMPTY_SEARCH } from "@/features/catalog/search";
import { parseServerMessage, type SearchView, type ServerMessage } from "@/lib/protocol";
import { PENDING_TTL_MS, SUGGESTION_TTL_MS, useUI } from "./ui-store";

let n = 0;
const msg = (seq: number, payload: object, extra: object = {}): ServerMessage =>
  ({ v: 1, kind: "ui.action", id: `a${++n}`, session_id: "s", seq, source: "agent", mode: "apply", caused_by: {}, caption: null, ts: "", payload, ...extra }) as ServerMessage;
const detail = (id: string) => ({ type: "OPEN_DETAIL", id });
const ui = () => useUI.getState();

beforeEach(() => {
  vi.useFakeTimers();
  ui().reset();
});
afterEach(() => void vi.useRealTimers());

describe("UI Protocol reducer", () => {
  it("applies a repeated action once", () => {
    const m = msg(1, detail("V001"));
    ui().applyServer(m);
    ui().applyServer(m);
    expect(ui().history).toHaveLength(1);
  });

  it("rejects an action older than the screen", () => {
    ui().applyServer(msg(5, detail("V005")));
    expect(ui().applyServer(msg(4, detail("V004")))).toBe("rejected");
    expect(ui().overlay.ids).toEqual(["V005"]);
  });

  it("asks for the results to be shown when the assistant searches, not for the buyer's own filter click", () => {
    const results = { type: "SET_RESULTS", search: EMPTY_SEARCH, vehicles: [], total: 0, relaxed: [], highlight_ids: [] };
    const before = ui().revealTick;
    ui().applyServer(msg(1, { type: "SEARCH_PENDING" }));
    ui().applyServer(msg(2, results));
    expect(ui().revealTick).toBe(before + 2);
    ui().applyServer(msg(3, results, { caused_by: { user_event_cseq: 1 } }));
    expect(ui().revealTick).toBe(before + 2);
  });

  it("starts clean from a snapshot", () => {
    ui().applyServer(msg(1, detail("V001")));
    ui().applyServer(msg(2, detail("V002"), { mode: "suggest" }));
    ui().applyServer(msg(9, { type: "SNAPSHOT", screen: { grid_ids: [], overlay: "none", overlay_ids: [] }, search: EMPTY_SEARCH, vehicles: [], total: 0, shortlist: [], last_seq: 9 }));
    expect([ui().history, ui().suggestion, ui().lastSeq]).toEqual([[], null, 9]);
  });

  it("never leaves the shimmer or a suggestion on screen forever", () => {
    ui().applyServer(msg(1, { type: "SEARCH_PENDING" }));
    ui().applyServer(msg(2, detail("V002"), { mode: "suggest" }));
    expect(ui().pending).toBe(false); // the offer ends the wait
    ui().applyServer(msg(3, { type: "SEARCH_PENDING" }));
    vi.advanceTimersByTime(PENDING_TTL_MS + 1);
    expect(ui().pending).toBe(false);
    vi.advanceTimersByTime(SUGGESTION_TTL_MS);
    expect(ui().suggestion).toBeNull();
  });

  it("stops a talked-over caption from growing", () => {
    const full = "This estate has a very large boot and a quiet diesel engine for long trips";
    ui().pushCaption("assistant", "a1", full, false);
    ui().cutCaption("a1", 2000);
    ui().pushCaption("assistant", "a1", `${full} and more`, false);
    const c = ui().captions[0];
    expect(`${c.text.replace(" …", "")} ${c.unheard}`).toBe(full);
    expect(c.text.length).toBeLessThan(40);
  });
});

describe("what the buyer is doing wins", () => {
  it("offers instead of opening while they are typing", () => {
    useUI.setState({ composing: true });
    expect(ui().applyServer(msg(1, detail("V001")))).toBe("deferred");
    expect([ui().overlay.kind, ui().suggestion?.local]).toEqual(["none", true]);
    ui().acceptSuggestion();
    expect(ui().overlay.ids).toEqual(["V001"]);
  });

  it("closes an open comparison when the assistant brings new results, not for a filter click or an offer", () => {
    const results = { type: "SET_RESULTS", search: EMPTY_SEARCH, vehicles: [], total: 0, relaxed: [], highlight_ids: [] };
    ui().applyServer(msg(1, { type: "OPEN_COMPARE", ids: ["V001", "V002"], rows: [] }));
    ui().applyServer(msg(2, results, { source: "user", caused_by: { user_event_cseq: 1 } }));
    ui().applyServer(msg(3, results, { mode: "suggest" }));
    expect(ui().overlay.kind).toBe("compare");
    ui().applyServer(msg(4, results));
    expect(ui().overlay.kind).toBe("none");
    ui().applyServer(msg(5, { type: "OPEN_HANDOFF_FORM", reason: "test drive", vehicle_id: null }));
    ui().applyServer(msg(6, results));
    expect(ui().overlay.kind).toBe("handoff");
  });

  it("explains an applied change and clears the activity when its tool ends", () => {
    ui().applyServer(msg(1, { type: "TOOL_ACTIVITY", call_id: "c", name: "update_search", state: "running" }));
    expect(ui().activity?.name).toBe("update_search");
    ui().applyServer(msg(2, { type: "SET_RESULTS", search: EMPTY_SEARCH, vehicles: [], total: 0, relaxed: ["widened the budget"], highlight_ids: [] }, { caption: "✦ No exact matches" }));
    ui().applyServer(msg(3, { type: "TOOL_ACTIVITY", call_id: "c", name: "update_search", state: "done" }));
    expect([ui().activity, ui().change?.relaxed]).toEqual([null, ["widened the budget"]]);
  });
});

const found = (filters: Partial<SearchView["filters"]>) => ({ type: "SET_RESULTS", search: { ...EMPTY_SEARCH, filters: { ...EMPTY_SEARCH.filters, ...filters } }, vehicles: [], total: 0, relaxed: [], highlight_ids: [] });
const echo = (cseq: number) => ({ source: "user", caused_by: { user_event_cseq: cseq } });

describe("one search state (ADR-0039)", () => {
  beforeEach(() => useUI.setState({ search: EMPTY_SEARCH, aiChanged: [] }));

  it("moves the controls the assistant changed, and marks them", () => {
    ui().applyServer(msg(1, found({ body_types: ["suv"], price_max: 25000 })));
    expect([ui().search.filters.body_types, ui().search.filters.price_max]).toEqual([["suv"], 25000]);
    expect(ui().aiChanged.sort()).toEqual(["body_types", "price_max"]);
    ui().changeSearch({ unset: ["price_max"] }, 1); // the buyer takes that control back
    expect([ui().search.filters.price_max, ui().aiChanged]).toEqual([null, ["body_types"]]);
  });

  it("leaves the controls alone while a change is only offered", () => {
    ui().applyServer(msg(1, found({ fuel: ["diesel"] }), { mode: "suggest" }));
    expect(ui().search.filters.fuel).toEqual([]);
    ui().acceptSuggestion();
    expect(ui().search.filters.fuel).toEqual(["diesel"]);
  });

  it("ignores the filters in the answer to an older click", () => {
    ui().changeSearch({ set: { fuel: ["petrol"] } }, 1);
    ui().changeSearch({ set: { fuel: ["petrol", "hybrid"] } }, 2);
    ui().applyServer(msg(1, found({ fuel: ["petrol"] }), echo(1)));
    expect(ui().search.filters.fuel).toEqual(["petrol", "hybrid"]);
    ui().applyServer(msg(2, found({ fuel: ["hybrid"] }), echo(2)));
    expect([ui().search.filters.fuel, ui().aiChanged]).toEqual([["hybrid"], []]);
  });

  it("remembers changes made while no server was listening", () => {
    ui().changeSearch({ set: { ulez_only: true } }, null);
    expect(ui().searchDirty).toBe(true);
    expect(parseServerMessage(JSON.stringify(msg(1, found({ ulez_only: true })))).ok).toBe(true);
  });
});

describe("inbound validation", () => {
  const good = msg(1, { type: "BACK" });

  it("tolerates fields it does not know yet", () => {
    expect(parseServerMessage(JSON.stringify({ ...good, added_later: 1 })).ok).toBe(true);
  });

  it("rejects an unknown payload type and keeps the seq for the ack", () => {
    const parsed = parseServerMessage(JSON.stringify({ ...good, payload: { type: "LAUNCH" } }));
    expect(parsed).toMatchObject({ ok: false, seq: 1 });
  });
});
