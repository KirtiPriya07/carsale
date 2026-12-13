"use client";

/**
 * AssistantController: the browser side of a voice session, built on the OFFICIAL @openai/agents-realtime WebRTC
 * transport (mic capture, peer connection, data channel, audio playback, interruption). Library-first (ADR-0028).
 *
 * Why it can talk to OUR server: the transport POSTs the raw SDP to a configurable `baseUrl` and reads the call id
 * from `Location`. We point it at /api/realtime/calls, so the OpenAI key and the locked session config stay on the
 * server (ADR-0002) while the audio goes browser <-> OpenAI directly.
 *
 * Resilience (ADR-0020, ADR-0031): localStorage keeps {id, token} until the buyer ends the conversation. After a
 * refresh, closed tab or network loss the screen and transcript are restored from GET /state (no AI), and resuming
 * opens a new call on the SAME session, seeded from durable server state.
 */
import { toast } from "sonner";

import { ApiError, endSessionApi, getSessionState, prepareSession, sendText, warmApi } from "@/lib/api";
import { report } from "@/lib/report";
import { Stopwatches } from "./latency";
import { replaceWith, type SearchDelta } from "@/features/catalog/search";
import { UiSocket, type SocketState } from "@/features/ui-protocol/socket";
import { useUI } from "@/stores/ui-store";

const KEY = "carsale.session";
const DISCONNECT_GRACE_MS = 6000;
const SOCKET_TIMEOUT_MS = 30_000;
const WARM_EVERY_MS = 60_000;
const DUCK_VOLUME = 0.2;
const DUCK_MAX_MS = 3000;
type Stored = { id: string; token: string; typed?: boolean }; // typed: a chat without voice
export type Layout = { grid: string[]; ids: string[]; part: string[]; columns: number; rev: number }; // part: cut off, within ids
type Transport = import("@openai/agents-realtime").OpenAIRealtimeWebRTC;

const read = (): Stored | null => {
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as Stored) : null;
  } catch {
    return null;
  }
};
const write = (s: Stored | null) => {
  try {
    if (s) localStorage.setItem(KEY, JSON.stringify(s));
    else localStorage.removeItem(KEY);
  } catch {
    /* storage blocked: resume simply won't be offered */
  }
};

/** A silent audio track so the transport can still negotiate audio when the mic is blocked (typed mode). */
function silentStream(): MediaStream {
  const ctx = new AudioContext();
  return ctx.createMediaStreamDestination().stream;
}

function speaker(muted: boolean): HTMLAudioElement {
  const el = new Audio();
  el.autoplay = true;
  el.muted = muted;
  return el;
}

class AssistantController {
  private transport: Transport | null = null;
  private socket: UiSocket | null = null;
  private layout: Layout | null = null; // the grid as last seen on screen
  private mic: MediaStream | null = null;
  private audioEl: HTMLAudioElement | null = null;
  private token: string | null = null;
  private sessionId: string | null = null;
  private starting = false;
  private hasMic = false;
  private rolling = false;
  private ducking = false; // server flag: talking over a reply lowers the volume until it counts as an interruption
  private unduck: ReturnType<typeof setTimeout> | null = null;
  private warmedAt = 0;
  private deltas = new Map<string, string>();
  private playing: { itemId: string; since: number } | null = null; // the reply being heard right now
  private replyItem: string | null = null;
  private watch = new Stopwatches((metric, ms) => this.uiEvent("latency", { metric, ms }));
  private grace: ReturnType<typeof setTimeout> | null = null;
  private offline: ReturnType<typeof setTimeout> | null = null;

  get live(): boolean {
    return this.sessionId !== null && this.socket !== null;
  }
  get session(): { id: string; token: string } | null {
    return this.sessionId && this.token ? { id: this.sessionId, token: this.token } : null;
  }

  /** The real microphone, once the buyer has turned voice on. */
  get micStream(): MediaStream | null {
    return this.hasMic ? this.mic : null;
  }

  // ------------------------------------------------------------------ restore after refresh
  async restore(): Promise<void> {
    const s = read();
    if (!s) return;
    try {
      const { snapshot, resumable } = await getSessionState(s.id, s.token);
      if (!resumable) return write(null);
      useUI.getState().applyServer(snapshot); // screen and transcript back instantly, no AI involved
      useUI.getState().setResumable(true);
    } catch (e) {
      // only forget the conversation if the server refuses it; offline or a restarting server is temporary
      if (e instanceof ApiError && (e.status === 401 || e.status === 404)) write(null);
      else useUI.getState().setResumable(true);
    }
  }

  // ------------------------------------------------------------------ warm-up
  /** Download the voice library while the page is idle, so the click does not wait for it. */
  prefetch(): void {
    void import("@openai/agents-realtime").catch(() => undefined);
  }

  /** The buyer is about to talk: open server connections. Creates no session and costs nothing. */
  warmUp(): void {
    if (this.live || Date.now() - this.warmedAt < WARM_EVERY_MS) return;
    this.warmedAt = Date.now();
    this.prefetch();
    void warmApi().catch(() => undefined);
  }

  // ------------------------------------------------------------------ start / stop
  /** Continue the unfinished conversation if there is one; only an explicit end starts a new transcript. */
  private async prepare(mode: "voice" | "text") {
    const stored = read();
    if (stored) {
      try {
        return await prepareSession(mode, stored);
      } catch (e) {
        if (!(e instanceof ApiError && e.code === "not_resumable")) throw e;
        write(null);
      }
    }
    const { search } = useUI.getState();
    useUI.setState({ captions: [], searchDirty: false });
    return prepareSession(mode, undefined, search); // the filters set by hand come along
  }

  /** Pick the unfinished conversation up the way it was being held: typed stays typed. */
  async resume(): Promise<void> {
    return read()?.typed ? this.startText() : this.start();
  }

  async start(): Promise<void> {
    if (this.starting || this.live) return;
    this.starting = true;
    const ui = useUI.getState();
    ui.setMode("connecting");
    this.watch.start("connect_session", "connect_call", "connect_greeting");
    try {
      // Text first: no microphone prompt and no spoken replies until the buyer chooses voice by unmuting.
      this.mic = silentStream();
      this.hasMic = false;

      const created = await this.prepare("voice");
      this.sessionId = created.session_id;
      this.token = created.ws_token;
      const sessionReady = performance.now();

      this.audioEl = this.audioEl ?? speaker(true);
      this.audioEl.muted = true;
      this.ducking = created.ducking ?? false;
      const transport = await this.createTransport(this.mic, this.audioEl);
      this.transport = transport;

      ui.setSession(created.session_id);
      ui.setResumable(false);
      useUI.setState({ textOnly: false, micMuted: true });

      await transport.connect({ apiKey: created.ws_token, model: created.model });
      write({ id: created.session_id, token: created.ws_token });

      // The UI socket is opened only AFTER the call is attached server-side: the server rejects /ws/ui for a session
      // that has no live runtime yet (found in the browser E2E: 4 rejected handshakes before this ordering).
      this.openSocket(created.session_id, created.ws_token);
      this.watch.stop("connect_call");
      this.watch.stop("connect_session", sessionReady);
      this.uiEvent("mic_state", { muted: true });
      this.uiEvent("voice_ready"); // queued by the library until the socket opens; the server then greets
    } catch (e) {
      await this.teardown();
      this.starting = false;
      // Voice unavailable (provider down / circuit breaker open): fall back to text chat with the same assistant.
      if (e instanceof ApiError && e.code === "voice_unavailable") {
        toast.info("Voice is unavailable right now, so we'll chat by text instead.");
        return this.startText();
      }
      useUI.getState().setMode("browse");
      useUI.getState().setResumable(read() !== null);
      toast.error(e instanceof ApiError ? e.message : "Couldn't start the voice session. You can keep browsing.");
    } finally {
      this.starting = false;
    }
  }

  private async createTransport(mic: MediaStream, audio: HTMLAudioElement): Promise<Transport> {
    const { OpenAIRealtimeWebRTC } = await import("@openai/agents-realtime");
    const transport = new OpenAIRealtimeWebRTC({
      baseUrl: `${location.origin}/api/realtime/calls`,
      useInsecureApiKey: true, // the "key" is our short-lived signed session token, never an OpenAI key
      audioElement: audio,
      mediaStream: mic,
    });
    // only the current call is listened to: a closed, replaced one is not a lost one
    transport.on("connection_change", (status) => {
      if (this.transport === transport) this.onConnection(status);
    });
    transport.on("*", (ev) => {
      if (this.transport === transport) this.onRealtimeEvent(ev as { type?: string } & Record<string, unknown>);
    });
    return transport;
  }

  /** The server asks for a follow-on call (length limit, or a lost control channel). Make before break: the new call
   * is connected first, the buyer stays in the conversation, and only then is the old one closed. */
  private async rollover(): Promise<void> {
    const current = this.session;
    const mic = this.mic;
    if (this.rolling || !current || !mic || !this.live) return;
    this.rolling = true;
    const muted = useUI.getState().micMuted;
    let next: Transport | null = null;
    try {
      const created = await prepareSession("voice", current);
      const audio = speaker(muted);
      next = await this.createTransport(mic, audio); // the same microphone feeds both while they overlap
      await next.connect({ apiKey: created.ws_token, model: created.model });
      if (this.sessionId !== current.id) return next.close(); // the buyer ended the conversation meanwhile
      const old = this.transport;
      const socket = this.socket;
      this.socket = null;
      this.transport = next;
      this.audioEl = audio;
      this.token = created.ws_token;
      this.ducking = created.ducking ?? false;
      this.deltas.clear();
      this.playing = null;
      this.replyItem = null;
      socket?.close();
      old?.close();
      write({ id: created.session_id, token: created.ws_token });
      this.openSocket(created.session_id, created.ws_token);
      this.uiEvent("mic_state", { muted });
      this.uiEvent("voice_ready");
      useUI.getState().setVoice("listening");
    } catch (e) {
      next?.close();
      report("voice.rollover_failed", e instanceof Error ? e.message : "unknown");
      await this.teardown();
      this.rolling = false;
      if (e instanceof ApiError && e.code === "voice_unavailable") return this.startText();
      useUI.getState().setMode("degraded");
      useUI.getState().setResumable(read() !== null);
    } finally {
      this.rolling = false;
    }
  }

  /** Text mode: same assistant, tools, guards and UI actions; no microphone, no WebRTC (Agents SDK on the server). */
  async startText(): Promise<void> {
    if (this.starting || this.live) return;
    this.starting = true;
    const ui = useUI.getState();
    ui.setMode("connecting");
    this.watch.start("connect_greeting");
    try {
      const created = await this.prepare("text");
      this.sessionId = created.session_id;
      this.token = created.ws_token;
      write({ id: created.session_id, token: created.ws_token, typed: true });
      ui.setSession(created.session_id);
      ui.setResumable(false);
      useUI.setState({ textOnly: true, micMuted: true });
      this.openSocket(created.session_id, created.ws_token); // the server greets on attach
      ui.setMode("assist");
    } catch (e) {
      await this.teardown();
      useUI.getState().setMode("browse");
      useUI.getState().setResumable(read() !== null);
      toast.error(e instanceof ApiError ? e.message : "Couldn't start the chat. You can keep browsing.");
    } finally {
      this.starting = false;
    }
  }

  /** The buyer ends the conversation: it is finished for good, also when it was only paused. */
  async stop(): Promise<void> {
    const s = this.session ?? read();
    await this.teardown();
    if (s) void endSessionApi(s.id, s.token).catch(() => undefined);
    write(null);
    const ui = useUI.getState();
    ui.reset(); // keeps the current results/filters on screen
    ui.setResumable(false);
  }

  /** Stop Ava mid-sentence (the SDK cancels the response and clears queued audio). */
  interrupt(): void {
    this.transport?.interrupt();
  }

  private async teardown(): Promise<void> {
    if (this.grace) clearTimeout(this.grace);
    this.grace = null;
    if (this.offline) clearTimeout(this.offline);
    this.offline = null;
    const socket = this.socket;
    this.socket = null; // first, so its "closed" state is not mistaken for a lost connection
    socket?.close();
    const transport = this.transport;
    this.transport = null;
    try {
      transport?.close();
    } catch {
      /* already closed */
    }
    this.mic?.getTracks().forEach((t) => t.stop());
    this.mic = null;
    useUI.setState({ micMuted: false, hearing: false });
    this.sessionId = this.token = null;
    this.deltas.clear();
    this.playing = null;
    this.replyItem = null;
    this.duck(false);
  }

  private duck(on: boolean): void {
    if (this.unduck) clearTimeout(this.unduck);
    this.unduck = on ? setTimeout(() => this.duck(false), DUCK_MAX_MS) : null;
    if (this.audioEl) this.audioEl.volume = on ? DUCK_VOLUME : 1;
  }

  // ------------------------------------------------------------------ connection state
  private onConnection(status: "connecting" | "connected" | "disconnected"): void {
    const ui = useUI.getState();
    if (status === "connected") {
      if (this.grace) clearTimeout(this.grace);
      if (ui.mode !== "assist") ui.setMode("assist");
      ui.setVoice("listening");
    } else if (status === "disconnected" && !this.rolling && (ui.mode === "assist" || ui.mode === "connecting")) {
      ui.setMode("reconnecting"); // brief blips recover; otherwise degrade to browse + Resume
      this.grace = setTimeout(() => void this.onLost(), DISCONNECT_GRACE_MS);
    }
  }

  private openSocket(id: string, token: string): void {
    const socket: UiSocket = new UiSocket(id, token, {
      onMessage: (m) => {
        const status = useUI.getState().applyServer(m);
        if (status === "deferred" && m.mode === "apply") this.reportOverlay(); // vetoed here: correct the mirror
        if (m.payload.type === "SET_RESULTS" && status === "applied") this.watch.stop("speech_to_results");
        if (m.payload.type === "ASSISTANT_MESSAGE") this.gotText();
        if (m.payload.type === "NOTICE") void this.onNotice(m.payload.kind);
        return status;
      },
      onState: (s) => {
        if (this.socket === socket) this.onSocketState(s);
      },
      getLastSeq: () => useUI.getState().lastSeq,
    });
    this.socket = socket;
    socket.connect();
    if (this.layout) socket.event("viewport", this.layout); // measured before there was a server to tell
    const { searchDirty, search } = useUI.getState();
    if (searchDirty) useUI.setState({ searchDirty: false, searchCseq: socket.search(replaceWith(search)) }); // changed meanwhile
  }

  private async onNotice(kind: string): Promise<void> {
    if (kind === "rotate") return this.rollover();
    if (kind === "to_text") {
      await this.teardown(); // voice cannot be kept up: the same conversation carries on, typed
      return this.startText();
    }
    if (kind === "paused" || kind === "maintenance") return this.suspend("browse");
    if (kind === "degraded") return this.suspend("degraded");
    if (kind === "ended") {
      await this.teardown(); // finished by the server (limit or policy): nothing to resume
      write(null);
      useUI.getState().setResumable(false);
    }
  }

  /** Drop the connection but keep the conversation: the buyer can resume it. */
  private async suspend(mode: "browse" | "degraded"): Promise<void> {
    if (!this.live) return;
    await this.teardown();
    const ui = useUI.getState();
    ui.setMode(mode);
    ui.setVoice("idle");
    ui.setSession(null);
    ui.setResumable(read() !== null);
  }

  private async onLost(): Promise<void> {
    if (!this.live) return;
    report("voice.connection_lost", useUI.getState().mode);
    await this.suspend("degraded");
    toast.warning("Connection lost. Tap Resume to pick up where you left off.");
  }

  private onSocketState(s: SocketState): void {
    if (this.rolling) return; // the server closes the old connection while the new call is being set up
    const ui = useUI.getState();
    if (s === "reconnecting") {
      if (ui.mode === "assist") ui.setMode("reconnecting");
      this.offline ??= setTimeout(() => void this.onLost(), SOCKET_TIMEOUT_MS);
    } else if (s === "open") {
      if (this.offline) clearTimeout(this.offline);
      this.offline = null;
      if (ui.mode === "reconnecting") ui.setMode("assist");
    } else if (s === "closed") {
      void this.onLost(); // the server no longer has this connection
    }
  }

  // ------------------------------------------------------------------ Realtime events (captions + voice state)
  private onRealtimeEvent(ev: { type?: string } & Record<string, unknown>): void {
    const ui = useUI.getState();
    const itemId = typeof ev.item_id === "string" ? ev.item_id : undefined;
    switch (ev.type) {
      case "input_audio_buffer.speech_started":
        if (this.ducking && this.playing) this.duck(true);
        this.watch.cancel("ttfa", "speech_to_results");
        ui.setVoice("listening"); // barge-in: react immediately, before any server round-trip
        useUI.setState({ hearing: true });
        // hold the buyer's place: their words are transcribed after the reply to them has started
        if (itemId) ui.pushCaption("user", itemId, "…", false);
        break;
      case "input_audio_buffer.speech_stopped":
        this.watch.start("ttfa", "speech_to_results");
        useUI.setState({ hearing: false });
        ui.setVoice("thinking");
        break;
      case "response.created":
        ui.setVoice("thinking");
        break;
      case "output_audio_buffer.started":
        this.watch.stop("ttfa");
        this.watch.stop("connect_greeting");
        ui.setVoice("speaking");
        if (this.replyItem) this.playing = { itemId: this.replyItem, since: performance.now() };
        break;
      case "output_audio_buffer.stopped":
        this.duck(false);
        this.playing = null;
        ui.setVoice("listening");
        break;
      case "output_audio_buffer.cleared": // talked over: freeze the caption at what had been played
        this.duck(false);
        if (this.playing) ui.cutCaption(this.playing.itemId, performance.now() - this.playing.since);
        this.playing = null;
        ui.setVoice("listening");
        break;
      case "conversation.item.truncated": // the provider's own figure for what was played
        if (itemId && typeof ev.audio_end_ms === "number") ui.cutCaption(itemId, ev.audio_end_ms);
        break;
      case "conversation.item.input_audio_transcription.completed":
        this.duck(false);
        if (!itemId) break;
        if (typeof ev.transcript === "string" && ev.transcript.trim()) {
          ui.pushCaption("user", itemId, ev.transcript.trim(), true);
        } else ui.dropCaption(itemId); // a cough, not words
        break;
      case "conversation.item.input_audio_transcription.failed":
        this.duck(false);
        if (itemId) ui.dropCaption(itemId);
        break;
      case "response.done":
        if (ui.voice === "thinking") ui.setVoice("listening"); // a text reply has no audio to wait for
        break;
      case "response.output_text.delta":
      case "response.output_audio_transcript.delta":
        if (itemId && typeof ev.delta === "string") {
          const t = (this.deltas.get(itemId) ?? "") + ev.delta;
          this.deltas.set(itemId, t);
          this.replyItem = itemId;
          if (useUI.getState().micMuted) this.gotText();
          if (this.playing && this.playing.itemId !== itemId) this.playing = { itemId, since: this.playing.since };
          ui.pushCaption("assistant", itemId, t, false);
        }
        break;
      case "response.output_text.done":
        if (itemId && typeof ev.text === "string") ui.pushCaption("assistant", itemId, ev.text, true);
        break;
      case "response.output_audio_transcript.done":
        if (itemId && typeof ev.transcript === "string") ui.pushCaption("assistant", itemId, ev.transcript, true);
        break;
    }
  }

  /** The first words of a written reply (muted voice session, or text mode). */
  private gotText(): void {
    this.watch.stop("reply_text");
    this.watch.stop("connect_greeting");
  }

  // ------------------------------------------------------------------ user -> server
  async send(text: string): Promise<void> {
    const t = text.trim();
    if (!t || !this.sessionId || !this.token) return;
    const messageId = crypto.randomUUID(); // idempotency key: a retried send is answered once
    useUI.getState().pushCaption("user", messageId, t, true);
    useUI.getState().setVoice("thinking");
    this.watch.start("reply_text");
    try {
      await sendText(this.sessionId, this.token, t, messageId);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : "Couldn't send that. Please try again.");
    }
  }

  /** The mic button is the text/voice switch. Off: type and read. On: talk, and Ava speaks. The server is told so the
   * agent replies in the matching way. The mic is only requested the first time the buyer turns voice on. */
  async setMuted(muted: boolean): Promise<void> {
    if (useUI.getState().textOnly) {
      if (!muted) await this.upgradeToVoice();
      return;
    }
    if (!this.mic) return;
    if (!muted && !this.hasMic && !(await this.openMic())) return;
    this.mic?.getAudioTracks().forEach((t) => {
      t.enabled = !muted;
    });
    if (this.audioEl) {
      this.audioEl.muted = muted; // instant silence, even mid-sentence
      if (!muted) void this.audioEl.play().catch(() => undefined);
    }
    useUI.setState((s) => ({
      micMuted: muted,
      ...(muted ? { micLevel: 0, hearing: false, captions: s.captions.filter((c) => c.final || c.role !== "user") } : {}),
    }));
    this.uiEvent("mic_state", { muted });
  }

  /** Swap the silent placeholder track for the real microphone on the live call (no reconnect). */
  private async openMic(): Promise<boolean> {
    try {
      const mic = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      const sender = this.transport?.connectionState.peerConnection?.getSenders()[0];
      if (!sender) {
        mic.getTracks().forEach((t) => t.stop());
        return false;
      }
      await sender.replaceTrack(mic.getAudioTracks()[0]);
      this.mic?.getTracks().forEach((t) => t.stop());
      this.mic = mic;
      this.hasMic = true;
      return true;
    } catch {
      toast.info("Microphone is blocked, so we'll keep chatting by text.");
      return false;
    }
  }

  /** From a text-only chat to voice: a call on the same conversation (ADR-0031), then turn the mic on. */
  private async upgradeToVoice(): Promise<void> {
    const s = read();
    if (s) write({ id: s.id, token: s.token });
    await this.teardown();
    await this.start();
    if (this.live && !useUI.getState().textOnly) await this.setMuted(false);
  }

  /** Tell the server what is really open, as the manual action that would have produced it. */
  private reportOverlay(): void {
    const { kind, ids, tab } = useUI.getState().overlay;
    if (kind === "detail") this.uiEvent("click_vehicle", { id: ids[0] });
    else if (kind === "compare") this.uiEvent("open_compare", { ids });
    else if (kind === "gallery") this.uiEvent("open_gallery", { id: ids[0], tab: tab ?? "interior" });
    else if (kind === "none") this.uiEvent("close_overlay");
  }

  viewport(layout: Layout): void {
    this.layout = layout;
    this.uiEvent("viewport", this.layout);
  }

  uiEvent(type: string, payload: Record<string, unknown> = {}): void {
    this.socket?.event(type, payload);
  }
  /** Send a filter change to the live session; null when there is none to send it to. */
  search(delta: SearchDelta): number | null {
    return this.live ? (this.socket?.search(delta) ?? null) : null;
  }
  engaged(): void {
    this.socket?.engaged();
  }
}

export const assistant = new AssistantController();
