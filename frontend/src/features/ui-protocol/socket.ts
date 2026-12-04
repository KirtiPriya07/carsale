/**
 * UI WebSocket client (UI Protocol v1) on top of `partysocket` (ReconnectingWebSocket): reconnection with
 * exponential backoff + jitter comes from the library. What stays ours is domain logic: zod-validated inbound
 * messages, acks, hello->snapshot, gap detection, cseq numbering (server dedupes by cseq), heartbeat, the throttled
 * "engaged" signal and the OUTBOX. The library's own queue is not used: it flushes BEFORE the "open" event, which
 * would deliver queued user events ahead of `ui.hello` (UI Protocol rule 3).
 */
import ReconnectingWebSocket from "partysocket/ws";

import { WS_URL } from "@/lib/api";
import type { SearchDelta } from "@/lib/generated/ClientMessage";
import { parseServerMessage, type ServerMessage } from "@/lib/protocol";
import { report } from "@/lib/report";

export type SocketState = "idle" | "connecting" | "open" | "reconnecting" | "closed";
type Handlers = {
  onMessage: (m: ServerMessage) => "applied" | "deferred" | "rejected";
  onState: (s: SocketState) => void;
  getLastSeq: () => number;
};

const HEARTBEAT_MS = 15_000;
const SNAPSHOT_WAIT_MS = 4_000;
const RESYNC_GAP_MS = 3_000;
const OUTBOX_MAX = 200;

export class UiSocket {
  private ws: ReconnectingWebSocket | null = null;
  private cseq = 0;
  private hb: ReturnType<typeof setInterval> | null = null;
  private snapshotTimer: ReturnType<typeof setTimeout> | null = null;
  private lastEngaged = 0;
  private lastResync = 0;
  private everOpened = false;
  private ready = false; // true once this connection has its SNAPSHOT
  private outbox: string[] = [];

  constructor(
    private sessionId: string,
    private token: string,
    private h: Handlers,
  ) {}

  connect(): void {
    this.h.onState("connecting");
    // the token is offered as a subprotocol so it never appears in a URL or an access log
    const ws = new ReconnectingWebSocket(`${WS_URL}/ws/ui/${this.sessionId}`, ["ui.v1", this.token], {
      minReconnectionDelay: 500,
      maxReconnectionDelay: 15_000,
      reconnectionDelayGrowFactor: 2,
      maxEnqueuedMessages: 0,
    });
    this.ws = ws;
    ws.addEventListener("open", () => {
      this.everOpened = true;
      this.h.onState("open");
      this.hello(); // the server always answers with a SNAPSHOT (ADR-0017); user events wait for it
      this.snapshotTimer = setTimeout(() => this.flush(), SNAPSHOT_WAIT_MS); // never hold them forever
      this.hb = setInterval(() => ws.send(JSON.stringify({ kind: "ui.heartbeat" })), HEARTBEAT_MS);
    });
    ws.addEventListener("message", (ev) => this.receive(typeof ev.data === "string" ? ev.data : ""));
    ws.addEventListener("close", (ev) => {
      this.stopTimers();
      this.ready = false;
      // 4401 bad token / 4404 unknown session / 1000 ended: do not retry
      if (ev.code === 4401 || ev.code === 4404 || ev.code === 1000) {
        ws.close();
        this.h.onState("closed");
      } else if (this.everOpened) {
        this.h.onState("reconnecting");
      }
    });
  }

  private receive(raw: string): void {
    const parsed = parseServerMessage(raw);
    if (!parsed.ok) {
      report("ui.rejected_message", parsed.reason);
      if (parsed.seq !== null) this.ack(parsed.seq, "rejected", parsed.reason); // the server's mirror must know
      return;
    }
    const msg = parsed.message;
    const snapshot = msg.payload.type === "SNAPSHOT";
    const last = this.h.getLastSeq();
    const gap = this.ready && !snapshot && last > 0 && msg.seq > last + 1;
    const status = this.h.onMessage(msg);
    if (snapshot) return this.flush();
    const transient = msg.payload.type === "TOOL_ACTIVITY" || (msg.payload.type === "ASSISTANT_MESSAGE" && !msg.payload.final);
    if (msg.source !== "user" && !transient) this.ack(msg.seq, status);
    if (gap && Date.now() - this.lastResync > RESYNC_GAP_MS) {
      this.lastResync = Date.now();
      this.hello(); // something was missed: ask for the whole screen again
    }
  }

  private hello(): void {
    this.ws?.send(JSON.stringify({ kind: "ui.hello", last_seq: this.h.getLastSeq() }));
  }

  private ack(seq: number, status: "applied" | "deferred" | "rejected", reason?: string): void {
    this.ws?.send(JSON.stringify({ kind: "ui.ack", seq, status, ...(reason ? { reason } : {}) }));
  }

  private flush(): void {
    if (this.snapshotTimer) clearTimeout(this.snapshotTimer);
    this.snapshotTimer = null;
    this.ready = true;
    for (const m of this.outbox.splice(0)) this.ws?.send(m);
  }

  /** User actions. Held while offline or before the snapshot; idempotent server-side via cseq. */
  event(type: string, payload: Record<string, unknown> = {}): void {
    this.deliver({ kind: "ui.event", cseq: ++this.cseq, type, payload });
  }

  /** The buyer used a filter control. Returns the change's number so its answer can be recognised. */
  search(delta: SearchDelta): number {
    this.deliver({ kind: "ui.search", cseq: ++this.cseq, delta });
    return this.cseq;
  }

  private deliver(m: object): void {
    const message = JSON.stringify(m);
    if (this.ready) this.ws?.send(message);
    else this.outbox = [...this.outbox, message].slice(-OUTBOX_MAX);
  }

  /** Throttled "the user is scrolling/hovering": lets the server apply the focus lock (UI Protocol rule 6). */
  engaged(): void {
    const now = Date.now();
    if (!this.ready || now - this.lastEngaged < 1000) return; // a stale "busy" signal is worth nothing later
    this.lastEngaged = now;
    this.event("engaged");
  }

  private stopTimers(): void {
    if (this.hb) clearInterval(this.hb);
    if (this.snapshotTimer) clearTimeout(this.snapshotTimer);
    this.hb = this.snapshotTimer = null;
  }

  close(): void {
    this.stopTimers();
    this.ws?.close(1000);
    this.h.onState("closed");
  }
}
