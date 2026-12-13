"use client";

/**
 * The single UI store. Screen state changes ONLY through `applyServer` (UI Protocol v1 reducer) or the explicit
 * manual-action helpers below (which the server mirrors via ui.event). CLAUDE.md rule 4.
 */
import { create } from "zustand";

import { applyDelta, changedKeys, EMPTY_SEARCH, touchedKeys, type SearchDelta, type SearchKey } from "@/features/catalog/search";
import type { DiffRow, FinanceExample, SearchView, ServerMessage, VehicleCard } from "@/lib/protocol";

export type Mode = "browse" | "connecting" | "assist" | "reconnecting" | "degraded" | "ended";
export type VoiceState = "idle" | "listening" | "thinking" | "speaking";
export type OverlayKind = "none" | "detail" | "compare" | "gallery" | "selection" | "handoff";

export interface Overlay {
  kind: OverlayKind;
  ids: string[];
  tab?: "interior" | "exterior";
  rows?: DiffRow[];
  finance?: FinanceExample;
  reason?: string;
}
export interface Caption {
  id: string;
  role: "user" | "assistant";
  text: string;
  final: boolean;
  unheard?: string; // generated, but the buyer talked over it (estimate)
  cut?: boolean;
}
export interface Suggestion {
  id: string;
  payload: ServerMessage["payload"];
  caption: string | null;
  local?: boolean; // held back by this browser, not by the server
}
export interface Change {
  caption: string;
  relaxed: string[];
  at: number;
}
export interface Activity {
  callId: string;
  name: string;
}
export interface Notice {
  kind: string;
  message: string;
}

const NO_OVERLAY: Overlay = { kind: "none", ids: [] };

export const PENDING_TTL_MS = 6_000;
export const SUGGESTION_TTL_MS = 20_000;
export const CHANGE_TTL_MS = 6_000;
const MANUAL_HOLD_MS = 3_000; // the buyer just opened or closed something: don't replace it under their hand
const SPEECH_CHARS_PER_S = 15; // same estimate as backend/app/realtime/transcript.py
const SEEN_MAX = 200;
const NOT_SCREEN = new Set(["ASSISTANT_MESSAGE", "NOTICE", "SNAPSHOT", "TOOL_ACTIVITY"]); // never stale: they don't replace the view

const CAR_VIEWS = new Set<OverlayKind>(["detail", "compare", "gallery", "selection"]); // new results close these
const OVERLAY_ACTIONS = new Set(["OPEN_DETAIL", "OPEN_COMPARE", "OPEN_GALLERY", "OPEN_SELECTION", "OPEN_HANDOFF_FORM", "CLOSE_OVERLAY", "BACK"]);

function typingInDialog(): boolean {
  if (typeof document === "undefined") return false;
  return Boolean(document.activeElement?.matches('[role="dialog"] input, [role="dialog"] textarea'));
}

/** Is the buyer in the middle of something an opening dialog would interrupt? */
function buyerBusy(s: { composing: boolean; manualAt: number }): boolean {
  return s.composing || Date.now() - s.manualAt < MANUAL_HOLD_MS || typingInDialog();
}

const seen = new Set<string>(); // action ids already applied (UI Protocol rule 2)
function remember(id: string): boolean {
  if (seen.has(id)) return false;
  seen.add(id);
  if (seen.size > SEEN_MAX) seen.delete(seen.values().next().value as string);
  return true;
}

/** The part of a reply that had been played after `heardMs`, cut at a word. */
export function heardEstimate(text: string, heardMs: number): string {
  const chars = Math.floor((Math.max(heardMs, 0) / 1000) * SPEECH_CHARS_PER_S);
  if (chars >= text.length) return text;
  const head = text.slice(0, chars);
  return head.slice(0, Math.max(head.lastIndexOf(" "), 0)).trimEnd();
}

interface UIState {
  mode: Mode;
  voice: VoiceState;
  micLevel: number;
  hearing: boolean; // the provider detects the buyer speaking right now
  sessionId: string | null;
  vehicles: VehicleCard[];
  total: number;
  relaxed: string[];
  highlightIds: string[];
  pending: boolean;
  focusedId: string | null;
  focusTick: number;
  revealTick: number; // the assistant is searching: bring the results into view
  overlay: Overlay;
  history: Overlay[];
  shortlist: string[];
  suggestion: Suggestion | null;
  captions: Caption[];
  notice: Notice | null;
  driver: "agent" | "user" | null;
  driverAt: number;
  lastSeq: number;
  resultsSeq: number; // the server action whose results the grid is showing
  resumable: boolean;
  textOnly: boolean;
  micMuted: boolean;
  composing: boolean; // unsent text in the chat box
  manualAt: number; // the buyer last opened or closed something by hand
  change: Change | null; // what the assistant just did, said on screen
  activity: Activity | null; // the tool running right now
  search: SearchView; // what the filter controls show: the buyer's and the assistant's changes both land here
  aiChanged: SearchKey[]; // controls the assistant set, marked on screen
  searchCseq: number; // the buyer's latest change sent to the server
  searchDirty: boolean; // changed while no server was listening

  /** The buyer used a control. `cseq` is set when the change was also sent to a live session. */
  changeSearch: (d: SearchDelta, cseq: number | null) => void;
  setMode: (m: Mode) => void;
  setVoice: (v: VoiceState) => void;
  setMicLevel: (n: number) => void;
  setSession: (id: string | null) => void;
  setResumable: (b: boolean) => void;
  setVehicles: (v: VehicleCard[], total: number) => void;
  /** Reducer for server -> client messages. Returns the ack status to send back. */
  applyServer: (m: ServerMessage, local?: boolean) => "applied" | "deferred" | "rejected";
  // manual (user) actions, mirrored to the server by the caller
  openDetail: (id: string) => void;
  openCompare: (ids: string[]) => void;
  openGallery: (id: string, tab?: "interior" | "exterior") => void;
  closeOverlay: () => void;
  toggleShortlist: (id: string) => void;
  acceptSuggestion: () => Suggestion | null;
  dismissSuggestion: () => void;
  pushCaption: (role: Caption["role"], id: string, text: string, final: boolean) => void;
  dropCaption: (id: string) => void;
  /** The buyer talked over a reply after `heardMs` of it had played. */
  cutCaption: (id: string, heardMs: number) => void;
  clearNotice: () => void;
  reset: () => void;
}

export const useUI = create<UIState>((set, get) => ({
  mode: "browse",
  voice: "idle",
  micLevel: 0,
  hearing: false,
  sessionId: null,
  vehicles: [],
  total: 0,
  relaxed: [],
  highlightIds: [],
  pending: false,
  focusedId: null,
  focusTick: 0,
  revealTick: 0,
  overlay: NO_OVERLAY,
  history: [],
  shortlist: [],
  suggestion: null,
  captions: [],
  notice: null,
  driver: null,
  driverAt: 0,
  lastSeq: 0,
  resultsSeq: 0,
  resumable: false,
  textOnly: false,
  micMuted: false,
  composing: false,
  manualAt: 0,
  change: null,
  activity: null,
  search: EMPTY_SEARCH,
  aiChanged: [],
  searchCseq: 0,
  searchDirty: false,

  changeSearch: (d, cseq) => {
    const touched = new Set(touchedKeys(d));
    set({
      search: applyDelta(get().search, d),
      aiChanged: get().aiChanged.filter((k) => !touched.has(k)),
      ...(cseq === null ? { searchDirty: true } : { searchCseq: cseq }),
    });
  },
  setMode: (mode) => set({ mode }),
  setVoice: (voice) => set({ voice }),
  setMicLevel: (micLevel) => set({ micLevel }),
  setSession: (sessionId) => {
    const previous = get().sessionId;
    if (sessionId && sessionId !== previous) {
      seen.clear();
      set({ sessionId, lastSeq: 0, resultsSeq: 0, searchCseq: 0 });
    } else set({ sessionId });
  },
  setResumable: (resumable) => set({ resumable }),
  setVehicles: (vehicles, total) => set({ vehicles, total, pending: false }),

  applyServer: (m, local = false) => {
    const p = m.payload;
    if (!local && p.type !== "SNAPSHOT") {
      if (!remember(m.id)) return "applied"; // a repeat: acknowledge, don't apply twice
      // out of order: a newer action has already been applied, so this one describes an older screen
      if (!NOT_SCREEN.has(p.type) && m.seq <= get().lastSeq) return "rejected";
    }
    const now = Date.now();
    const agent = m.source === "agent";
    // Never apply a suggestion silently: the user's current view wins (UI Protocol rule 5).
    // The server's conflict rule only sees scrolling and clicks; what has focus is only known here.
    const vetoed = !local && agent && OVERLAY_ACTIONS.has(p.type) && buyerBusy(get());
    if ((m.mode === "suggest" || vetoed) && p.type !== "NOTICE" && p.type !== "SNAPSHOT") {
      set({
        suggestion: { id: m.id, payload: p, caption: m.caption ?? null, local: vetoed && m.mode === "apply" },
        pending: false,
        lastSeq: Math.max(get().lastSeq, m.seq),
      });
      return "deferred";
    }
    const drives = agent && !NOT_SCREEN.has(p.type);
    const base = { lastSeq: Math.max(get().lastSeq, m.seq), driver: drives ? ("agent" as const) : get().driver, driverAt: drives ? now : get().driverAt };
    if (agent && m.caption) set({ change: { caption: m.caption, relaxed: p.type === "SET_RESULTS" ? p.relaxed : [], at: now } });
    const push = (o: Overlay) => set({ ...base, history: [...get().history, get().overlay].slice(-10), overlay: o });
    switch (p.type) {
      case "SEARCH_PENDING":
        set({ ...base, pending: true, revealTick: get().revealTick + (agent ? 1 : 0) });
        break;
      case "SET_RESULTS": {
        const cseq = m.caused_by?.user_event_cseq;
        const byControl = typeof cseq === "number";
        // the answer to an older click must not move a control the buyer has changed again since
        const search = byControl && cseq < get().searchCseq ? get().search : p.search;
        const marked = byControl ? get().aiChanged : [...new Set([...get().aiChanged, ...changedKeys(get().search, search)])];
        // new cars from the assistant (or an accepted offer) must not load unseen behind an open car view
        const close = ((agent && !byControl) || local) && CAR_VIEWS.has(get().overlay.kind) && !typingInDialog();
        set({
          ...base,
          resultsSeq: m.seq,
          ...(close ? { overlay: NO_OVERLAY, history: [...get().history, get().overlay].slice(-10) } : {}),
          // not for the answer to the buyer's own filter click; yes for an offer they accepted
          revealTick: get().revealTick + ((agent && !byControl) || local ? 1 : 0),
          search,
          aiChanged: marked,
          searchDirty: false,
          vehicles: p.vehicles,
          total: p.total,
          relaxed: p.relaxed,
          highlightIds: p.highlight_ids,
          pending: false,
          suggestion: null,
        });
        break;
      }
      case "FOCUS_VEHICLE":
        set({ ...base, focusedId: p.id, focusTick: get().focusTick + 1 });
        break;
      case "OPEN_DETAIL":
        push({ kind: "detail", ids: [p.id] });
        break;
      case "OPEN_COMPARE":
        push({ kind: "compare", ids: p.ids, rows: p.rows });
        break;
      case "OPEN_GALLERY":
        push({ kind: "gallery", ids: [p.id], tab: p.tab });
        break;
      case "OPEN_SELECTION":
        push({ kind: "selection", ids: [p.id], finance: p.finance });
        break;
      case "OPEN_HANDOFF_FORM":
        push({ kind: "handoff", ids: p.vehicle_id ? [p.vehicle_id] : [], reason: p.reason });
        break;
      case "SHORTLIST_SET":
        set({ ...base, shortlist: p.ids });
        break;
      case "CLOSE_OVERLAY":
        set({ ...base, overlay: NO_OVERLAY });
        break;
      case "BACK": {
        const h = [...get().history];
        set({ ...base, overlay: h.pop() ?? NO_OVERLAY, history: h });
        break;
      }
      case "ASSISTANT_MESSAGE": // text mode: the reply arrives over the UI socket (voice streams captions over WebRTC)
        get().pushCaption("assistant", p.message_id, p.text, p.final);
        set({ ...base, voice: p.final ? "listening" : "thinking" });
        break;
      case "TOOL_ACTIVITY":
        if (p.state === "running") set({ ...base, activity: { callId: p.call_id, name: p.name } });
        else set({ ...base, ...(get().activity?.callId === p.call_id ? { activity: null } : {}), ...(p.state === "failed" ? { pending: false } : {}) });
        break;
      case "NOTICE":
        set({ ...base, notice: { kind: p.kind, message: p.message }, mode: p.kind === "ended" ? "ended" : p.kind === "degraded" ? "degraded" : get().mode });
        break;
      case "SNAPSHOT": {
        const s = p.screen;
        set({
          lastSeq: p.last_seq,
          resultsSeq: p.last_seq,
          vehicles: p.vehicles,
          search: p.search,
          aiChanged: get().aiChanged.filter((k) => !changedKeys(get().search, p.search).includes(k)),
          searchCseq: 0, // a new connection numbers its changes from the start
          total: p.total,
          shortlist: p.shortlist,
          pending: false,
          activity: null,
          change: null,
          // nothing from before the snapshot survives it: BACK must not return to a screen from before a reconnect
          history: [],
          suggestion: null,
          highlightIds: [],
          relaxed: [],
          overlay: s.overlay === "none" ? NO_OVERLAY : { kind: s.overlay, ids: s.overlay_ids, tab: s.gallery_tab ?? undefined },
          focusedId: s.focused_id ?? null,
          // after a refresh the transcript comes back from the server; a live one is never overwritten
          captions: get().captions.length ? get().captions : (p.captions ?? []).map((c, i) => ({ id: `history-${i}`, role: c.role === "user" ? ("user" as const) : ("assistant" as const), text: c.text ?? "", unheard: c.unheard, cut: Boolean(c.unheard), final: true })),
        });
        break;
      }
    }
    return "applied";
  },

  openDetail: (id) => set({ manualAt: Date.now(), overlay: { kind: "detail", ids: [id] }, history: [...get().history, get().overlay].slice(-10), driver: "user", driverAt: Date.now(), focusedId: id }),
  openCompare: (ids) => set({ manualAt: Date.now(), overlay: { kind: "compare", ids }, history: [...get().history, get().overlay].slice(-10), driver: "user", driverAt: Date.now() }),
  openGallery: (id, tab = "interior") => set({ manualAt: Date.now(), overlay: { kind: "gallery", ids: [id], tab }, history: [...get().history, get().overlay].slice(-10), driver: "user", driverAt: Date.now() }),
  closeOverlay: () => set({ manualAt: Date.now(), overlay: NO_OVERLAY, driver: "user", driverAt: Date.now() }),
  toggleShortlist: (id) => {
    const s = get().shortlist;
    set({ shortlist: s.includes(id) ? s.filter((x) => x !== id) : [...s, id], driver: "user", driverAt: Date.now() });
  },
  acceptSuggestion: () => {
    const sug = get().suggestion;
    if (!sug) return null;
    // Re-run through the reducer as an applied action.
    get().applyServer({ v: 1, kind: "ui.action", id: sug.id, session_id: get().sessionId ?? "", seq: get().lastSeq, source: "user", mode: "apply", caused_by: {}, caption: sug.caption, payload: sug.payload, ts: "" } as ServerMessage, true);
    set({ suggestion: null });
    return sug;
  },
  dismissSuggestion: () => set({ suggestion: null }),
  pushCaption: (role, id, text, final) => {
    const caps = get().captions;
    const i = caps.findIndex((c) => c.id === id);
    if (i >= 0 && caps[i].cut) return; // talked over: late transcript deltas must not keep it growing
    const next = i >= 0 ? caps.map((c, j) => (j === i ? { ...c, text, final } : c)) : [...caps, { id, role, text, final }];
    set({ captions: next.slice(-30) });
  },
  dropCaption: (id) => set({ captions: get().captions.filter((c) => c.id !== id) }),
  cutCaption: (id, heardMs) =>
    set({
      captions: get().captions.map((c) => {
        if (c.id !== id) return c;
        const full = [c.text.replace(/ ?…$/, ""), c.unheard].filter(Boolean).join(" ");
        const heard = heardEstimate(full, heardMs);
        if (heard === full) return c;
        return { ...c, text: `${heard} …`.trim(), unheard: full.slice(heard.length).trim(), cut: true, final: true };
      }),
    }),
  clearNotice: () => set({ notice: null }),
  reset: () => {
    seen.clear();
    set({ mode: "browse", micMuted: false, voice: "idle", micLevel: 0, hearing: false, sessionId: null, pending: false, overlay: NO_OVERLAY, history: [], suggestion: null, notice: null, captions: [], highlightIds: [], driver: null, lastSeq: 0, composing: false, manualAt: 0, change: null, activity: null, aiChanged: [], searchCseq: 0 });
  },
}));

// A search shimmer or an offered change never outlives its moment: a failed tool must not leave either on screen.
let pendingTimer: ReturnType<typeof setTimeout> | undefined;
let suggestionTimer: ReturnType<typeof setTimeout> | undefined;
let changeTimer: ReturnType<typeof setTimeout> | undefined;
let activityTimer: ReturnType<typeof setTimeout> | undefined;
useUI.subscribe((s, prev) => {
  if (s.pending !== prev.pending) {
    clearTimeout(pendingTimer);
    if (s.pending) pendingTimer = setTimeout(() => useUI.setState({ pending: false }), PENDING_TTL_MS);
  }
  if (s.change !== prev.change) {
    clearTimeout(changeTimer);
    if (s.change) changeTimer = setTimeout(() => useUI.setState({ change: null }), CHANGE_TTL_MS);
  }
  if (s.activity !== prev.activity) {
    clearTimeout(activityTimer);
    if (s.activity) activityTimer = setTimeout(() => useUI.setState({ activity: null }), PENDING_TTL_MS);
  }
  if (s.suggestion !== prev.suggestion) {
    clearTimeout(suggestionTimer);
    if (s.suggestion) suggestionTimer = setTimeout(() => useUI.setState({ suggestion: null }), SUGGESTION_TTL_MS);
  }
});

/** Who has the wheel (PLAN: control handoff). Derived, never stored. */
export type Control = "browsing" | "ai_driving" | "co_pilot";
export function controlOf(s: Pick<UIState, "mode" | "driver" | "driverAt">, now = Date.now()): Control {
  if (s.mode !== "assist") return "browsing";
  const recent = now - s.driverAt < 5000;
  if (recent && s.driver === "agent") return "ai_driving";
  if (recent && s.driver === "user") return "co_pilot";
  return "co_pilot";
}
