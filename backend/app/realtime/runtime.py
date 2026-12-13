"""SessionRuntime: one per live session. Memory is a CACHE; the database is the truth (ADR-0019).

Owns: sideband events -> tool execution -> UI actions (UI Protocol v1), user UI events -> screen mirror + model
context note, conflict rule (user vs agent -> suggest), budget/idle/time watchdog, transcripts and usage.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import time
import uuid
from dataclasses import dataclass
from typing import Any

import structlog
from fastapi import WebSocket
from pydantic import BaseModel, TypeAdapter, ValidationError

from app.core.config import get_settings
from app.db.base import SessionLocal
from app.domain.intent import wants_reset
from app.domain.layout import describe_rows, scroll_position
from app.domain.search import SearchState
from app.domain.session import SessionAggregate, forget_needs, stated_name
from app.events.bus import Event, bus
from app.guard import engine as guard_engine
from app.guard import policy
from app.guard.numbers import collect_numbers, unsupported_prices
from app.protocol.ui import (
    AssistantMessage,
    ClientMessage,
    FocusVehicle,
    Notice,
    OpenCompare,
    OpenDetail,
    OpenGallery,
    ScreenState,
    SearchPending,
    SearchView,
    SetResults,
    ShortlistSet,
    Snapshot,
    ToolActivity,
    UIAck,
    UIAction,
    UIEvent,
    UIHeartbeat,
    UIHello,
    UISearch,
    VehicleCard,
    surface_of,
)
from app.realtime import persistence as store
from app.realtime import transcript
from app.realtime.backchannel import Overlap
from app.realtime.handoff import Handoff
from app.realtime.responses import ResponseScheduler
from app.realtime.sideband import Sideband
from app.repo.vehicles import card_from_vehicle, get_by_short_ids, hero_image, images_for
from app.retrieval.apply import apply_search
from app.tools.base import ToolContext, ToolOutcome, registry
from app.usage.metered import MeteredClient

log = structlog.get_logger()
_client_msg = TypeAdapter(ClientMessage)

TOOL_TIMEOUT_S = 4.0
TRANSCRIPT_WAIT_S = 2.5  # a tool that depends on the buyer's words waits this long for their transcript
ENGAGED_LOCK_S = 2.5  # user scrolled/hovered/clicked this recently -> don't move their viewport (UI Protocol rule 6)
LEASE_S = 45
HISTORY_CAPTIONS = 30  # transcript lines shown again after a resume
WRAP_UP_AT = 0.8
ROTATE_QUIET_GRACE_S = 60  # past the rollover time, wait this long at most for a pause in the conversation
ROTATE_CLIENT_S = 30  # the browser has this long to open the follow-on call before we hang up anyway


MAX_DRIFT_REASSERTS = 5
SIDEBAND_WAIT_S = 8.0  # typed input right after connecting waits this long for the control channel
# measured in the browser, where the audio is (milliseconds)
LATENCY_METRICS = ("connect_session", "connect_call", "connect_greeting", "ttfa", "speech_to_results", "reply_text")
LATENCY_MAX_MS = 120_000
MAX_GRID = 48  # the most cars the storefront ever shows at once
MEASURE_WAIT_S = 1.5  # longest a reply waits for the browser to report what new results look like


@dataclass
class Suggestion:
    """A screen change that was offered instead of applied, with the state it brings if accepted."""

    action: UIAction
    screen: ScreenState
    search: SearchState
    result_ids: list[str]
    total: int


def locked_view(session: dict[str, Any]) -> dict[str, Any]:
    """The security-relevant slice of a Realtime session. Compared against the server's locked config."""
    audio = session.get("audio") or {}
    inp, out = audio.get("input") or {}, audio.get("output") or {}
    return {
        "instructions": session.get("instructions"),
        "tools": sorted(t.get("name", "") for t in session.get("tools") or []),
        "tool_choice": session.get("tool_choice"),
        "max_output_tokens": session.get("max_output_tokens"),
        "output_modalities": session.get("output_modalities"),
        "turn_detection": (inp.get("turn_detection") or {}).get("type"),
        "voice": out.get("voice"),
        "transcription": (inp.get("transcription") or {}).get("model"),
    }


class SessionRuntime:
    def __init__(self, agg: SessionAggregate, metered: MeteredClient, model: str, call_id: str | None,
                 mode: str = "voice") -> None:
        self.agg = agg
        self.metered = metered
        self.model = model
        self.call_id = call_id
        self.mode = mode
        self.sb: Sideband | None = None
        self._sideband_ready = asyncio.Event()
        self._greet_wanted = False
        self.sockets: set[WebSocket] = set()
        self.started = time.monotonic()
        self.last_activity = time.monotonic()
        self.ending = False
        self._ended = asyncio.Event()
        self.resumed = False  # this connection continues an earlier part of the same conversation
        self.resume_context = ""
        self._epoch = uuid.uuid4().hex[:8]  # makes browser sequence numbers unique per connection
        self.ai_down = False
        self._undelivered: tuple[str, str] | None = None  # a drop notice no browser has seen yet
        self.overlap = Overlap(self._interrupt)
        self._audio_playing = False
        self._timeouts: set[tuple[int, str]] = set()  # (turn, tool) that already ran out of time once
        self._items: dict[str, tuple[int, str | None]] = {}  # item id -> (position, previous item id)
        self._tasks: set[asyncio.Task[Any]] = set()
        self._handled_calls: set[str] = set()
        self._turn_tools: dict[str, list[asyncio.Task[Any]]] = {}  # response_id -> running tool calls
        self._followups = 0  # tool turns whose single follow-up reply is still pending
        self._buyer_speaking = False
        self._words_in = asyncio.Event()  # cleared while the buyer's latest speech is not yet transcribed
        self._words_in.set()
        self.rotating = False
        self._rotate_at = 0.0
        self.handoff = Handoff(self)
        self._tool_started: dict[str, float] = {}
        self._last_user_event: dict[str, float] = {}  # surface -> monotonic ts of the latest manual action
        self._engaged_at = 0.0
        self._note_n = 0
        self._note_id: str | None = None
        self._last_note = ""
        self._note_lock = asyncio.Lock()
        self._results_seq = 0  # the action that put the current results on screen
        self._measured = asyncio.Event()  # cleared from new results until the browser says what of them shows
        self._measured.set()
        self._mic_muted = False
        self._wrapped_up = False
        self._greeted = False
        self._cards: dict[str, VehicleCard] = {}
        self._captions: list[dict[str, str]] = []
        self._pending_suggestion: Suggestion | None = None
        self._cseq_seen: set[int] = set()
        self._message_ids: set[str] = set()
        self._heard_ms: dict[str, int] = {}
        self._audio_ms: dict[str, int] = {}
        self._watchdog: asyncio.Task[None] | None = None
        self.turn = 0  # one per buyer turn (speech or typed); "latest intent wins" is decided against it
        self.responses = ResponseScheduler(lambda: self.turn)
        self._current_response = ""
        self._response_turn: dict[str, int] = {}
        self._call_response: dict[str, str] = {}
        self._cancelled: set[str] = set()
        # Tools mutate the shared session aggregate, so they run one at a time, in the order the model called them.
        # Without this a slow search from an earlier turn could finish last and overwrite the newer one.
        self._state_lock = asyncio.Lock()
        self.turn_lock = asyncio.Lock()  # text mode: one typed turn at a time
        self.unbilled: tuple[int, float] = (0, 0.0)  # text-mode usage not yet added to the session
        self._turns: set[asyncio.Task[Any]] = set()  # not in _tasks: a turn may itself end the session
        # Locked Realtime config (ADR-0002). The browser shares the data channel, so it CAN send session.update;
        # we re-assert this whenever the live session drifts from it.
        self.locked: dict[str, Any] | None = None
        self._drift_count = 0
        self._corrections = 0
        self._handoff_intent = False  # buyer asked for a human/test drive; code opens the form if the model only talks
        self._handoff_called = False
        self._reset_pending = False  # buyer asked to start over and the search has not been cleared yet
        self.tool_trace: list[dict[str, Any]] = []  # per-turn tool calls (evals read this; cleared each text turn)
        self.last_guard: dict[str, Any] | None = None
        self._known_numbers: set[int] = set()  # numbers from tool results / buyer, for the spoken-number check
        self.text_history: list[Any] = []  # text-mode conversation (Agents SDK input items)

    # ------------------------------------------------------------------ plumbing
    @property
    def known_numbers(self) -> set[int]:
        return self._known_numbers

    def remember_numbers(self, source: str) -> None:
        self._known_numbers |= collect_numbers(source)

    def spawn(self, coro: Any, name: str = "task") -> asyncio.Task[Any]:
        t = asyncio.create_task(coro, name=name)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        t.add_done_callback(lambda x: x.cancelled() or x.exception() is None or log.error(
            "runtime.task_failed", task=name, error=repr(x.exception())))
        return t

    async def log(self, kind: str, payload: dict[str, Any], key: str | None = None,
                  item_id: str | None = None) -> None:
        event = Event(session_id=self.agg.session_id, kind=kind, payload=payload,
                      key=key or f"{self.agg.session_id}:{kind}:{uuid.uuid4().hex}")
        if item_id:
            event.item_id = item_id
            if known := self._items.get(item_id):  # order by when it entered the conversation, not by now
                event.position, event.previous_item_id = known
        await bus.publish(event)

    async def attach_sideband(self, sb: Sideband) -> None:
        """The control channel connects AFTER the browser has its SDP answer (it is not on the audio path)."""
        if self.ending:
            await sb.close()
            return
        self.sb = sb
        if self.locked is not None:  # the browser could have changed the session before we were listening
            await sb.send({"type": "session.update",
                           "session": {k: v for k, v in self.locked.items() if k != "model"}})
        self._sideband_ready.set()
        await self.inject_screen_note()
        if self._greet_wanted:
            await self.greet()

    async def start(self, sb: Sideband | None) -> None:
        self.sb = sb
        await self.restore()
        self._watchdog = asyncio.create_task(self._watch(), name="watchdog")
        await self.log("session_resumed" if self.resumed else "session_started",
                       {"mode": self.mode, "model": self.model, "call_id": bool(self.call_id)})

    async def restore(self) -> None:
        """Rebuild this conversation's memory from the database (ADR-0019). A no-op for a brand new one."""
        if not await store.max_event_seq(self.agg.session_id):
            return
        self._captions = await store.recent_utterances(self.agg.session_id, HISTORY_CAPTIONS)
        self.text_history = [{"role": c["role"], "content": c["text"]} for c in self._captions[-12:]]
        self.remember_numbers(" ".join(c["text"] for c in self._captions))
        await self.handoff.restore()

    # ------------------------------------------------------------------ UI websocket
    async def attach_ui(self, ws: WebSocket) -> None:
        self.sockets.add(ws)
        await store.touch_lease(self.agg.session_id, LEASE_S)
        if self.mode == "text" and not self._greeted:  # deterministic greeting: no LLM cost, always the AI disclosure
            self._greeted = True
            from app.realtime import text_agent

            hello = text_agent.WELCOME_BACK if self.resumed else text_agent.greeting(self)
            await text_agent._say(self, hello)  # noqa: SLF001

    def detach_ui(self, ws: WebSocket) -> None:
        self.sockets.discard(ws)

    async def _send_ui(self, action: UIAction) -> None:
        dead = []
        for ws in list(self.sockets):
            try:
                await ws.send_text(action.model_dump_json())
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.sockets.discard(ws)

    async def emit_ui(self, payload: BaseModel, source: str = "agent", caption: str | None = None,
                      tool_call_id: str | None = None, started_at: float | None = None,
                      superseded: bool = False, user_cseq: int | None = None) -> str:
        """Assign seq, apply the conflict rule, push to the browser, log. Returns the final mode."""
        surface = surface_of(payload)
        mode = "apply"
        if source == "agent" and surface != "none":
            last = self._last_user_event.get(surface)
            if superseded or (started_at is not None and last is not None and last > started_at):
                mode = "suggest"  # the buyer talked over this reply, or acted on the surface after the tool began
            elif (isinstance(payload, FocusVehicle)
                  and time.monotonic() - self._engaged_at < ENGAGED_LOCK_S):
                return "dropped"  # focus lock: never yank the viewport while the user is engaged
        action = UIAction.model_validate({
            "session_id": str(self.agg.session_id), "seq": self.agg.next_seq(), "source": source, "mode": mode,
            "caption": caption, "payload": payload.model_dump(), 
            "caused_by": {"tool_call_id": tool_call_id, "user_event_cseq": user_cseq},
        })
        if isinstance(payload, SetResults):
            self._cards.update({c.id: c for c in payload.vehicles})  # an offered search must not unname the grid
            if mode == "apply":
                self._results_seq = action.seq
                if self.sockets:
                    self._measured.clear()
        await self._send_ui(action)
        await self.log("ui_action", {"type": action.payload.type, "mode": mode, "source": source, "seq": action.seq,
                                     "caption": caption}, key=f"ui:{action.id}")
        return mode

    async def run_turn(self, coro: Any) -> Any:
        """Run a typed turn to completion even if the HTTP request that carried it goes away."""
        task = asyncio.create_task(coro, name="text-turn")
        self._turns.add(task)
        task.add_done_callback(self._turns.discard)
        return await asyncio.shield(task)

    async def stream_message(self, message_id: str, text: str) -> None:
        """A partial reply for the screen. Not logged: only the final text is part of the record."""
        await self._send_ui(UIAction(session_id=str(self.agg.session_id), seq=self.agg.next_seq(), source="agent",
                                     payload=AssistantMessage(message_id=message_id, text=text, final=False)))

    async def activity(self, call_id: str, name: str, state: str) -> None:
        """Transient: shown while it lasts, not part of the record (tool calls are logged in full anyway)."""
        if self.sockets:
            payload = ToolActivity.model_validate({"call_id": call_id, "name": name, "state": state})
            await self._send_ui(UIAction(session_id=str(self.agg.session_id), seq=self.agg.next_seq(),
                                         source="agent", payload=payload))

    async def load_cards(self, ids: list[str] | None = None) -> None:
        """Every car on screen must be nameable, however it got there (resume, reconnect, the buyer's own filters)."""
        screen = self.agg.screen
        wanted = ids if ids is not None else [*screen.grid_ids, *screen.overlay_ids, *self.agg.shortlist]
        missing = [i for i in dict.fromkeys(wanted) if i not in self._cards]
        if not missing:
            return
        async with SessionLocal() as db:
            found = await get_by_short_ids(db, self.agg.tenant_id, missing)
            imgs = await images_for(db, [v.model_key for v in found.values()])
        self._cards.update({i: card_from_vehicle(v, hero_image(imgs.get(v.model_key), v.colour))
                            for i, v in found.items()})

    async def build_snapshot(self) -> UIAction:
        agg = self.agg
        ids = list(agg.screen.grid_ids)
        await self.load_cards(ids)
        cards = [self._cards[i] for i in ids if i in self._cards]
        snap = Snapshot(screen=agg.screen, search=SearchView.of(agg.search), vehicles=cards,
                        total=agg.last_total or len(cards), shortlist=agg.shortlist,
                        captions=self._captions[-HISTORY_CAPTIONS:], last_seq=agg.seq)
        return UIAction(session_id=str(agg.session_id), seq=agg.seq, source="system", payload=snap)

    async def on_ui_message(self, ws: WebSocket, raw: str) -> None:
        try:
            msg = _client_msg.validate_json(raw)
        except ValidationError as e:
            log.warning("ui.bad_message", error=str(e)[:200])
            return
        if not isinstance(msg, UIHeartbeat) and getattr(msg, "type", "") not in ("latency", "viewport"):
            # (an open tab is not activity)
            self.last_activity = time.monotonic()
        if isinstance(msg, UIHello):
            snap = await self.build_snapshot()  # always snapshot on (re)connect (ADR-0017)
            await ws.send_text(snap.model_dump_json())
            if self._undelivered:
                await self.notify(*self._undelivered)
                self._undelivered = None
        elif isinstance(msg, UIHeartbeat):
            await store.touch_lease(self.agg.session_id, LEASE_S)
        elif isinstance(msg, UIAck):
            await self.log("ui_ack", {"seq": msg.seq, "status": msg.status, "reason": msg.reason},
                           key=f"ack:{self.agg.session_id}:{msg.seq}:{msg.status}")
        elif isinstance(msg, UIEvent):
            await self.on_user_event(msg)
        elif isinstance(msg, UISearch):
            await self.on_user_search(msg)

    # ------------------------------------------------------------------ manual (user) actions
    async def on_user_event(self, ev: UIEvent) -> None:
        if ev.type == "viewport":  # latest wins and repeating it is harmless, so no replay filter
            await self._on_viewport(ev.payload)
            return
        if ev.cseq in self._cseq_seen:  # outbox replay after reconnect: idempotent
            return
        self._cseq_seen.add(ev.cseq)
        agg, p, now = self.agg, ev.payload, time.monotonic()
        if ev.type == "engaged":
            self._engaged_at = now
            return
        if ev.type == "latency":
            metric, ms = p.get("metric"), p.get("ms")
            if metric in LATENCY_METRICS and isinstance(ms, int) and 0 <= ms <= LATENCY_MAX_MS:
                await self.log("latency", {"metric": metric, "ms": ms}, key=self._event_key(ev.cseq))
            return
        if ev.type == "voice_ready":
            await self.greet()
            return
        if ev.type == "mic_state":
            self._mic_muted = bool(p.get("muted"))
            self._buyer_speaking = False  # the buffer is cleared below, so no speech_stopped will follow
            self._words_in.set()
            if self.sb is not None and self.sb.connected:
                # A mute mid-sentence otherwise leaves the VAD holding a half-captured turn that swallows what is
                # typed next (seen in a real session: typed "show" after muting, no reply for 2+ minutes).
                await self.sb.send({"type": "input_audio_buffer.clear"})
            await self.log("mic_state", {"muted": self._mic_muted}, key=self._event_key(ev.cseq))
            await self.inject_screen_note()
            return
        if ev.type == "suggestion_accept" and self._pending_suggestion:
            offer, self._pending_suggestion = self._pending_suggestion, None
            agg.screen = offer.screen
            if isinstance(offer.action.payload, SetResults):
                agg.search, agg.last_result_ids, agg.last_total = offer.search, offer.result_ids, offer.total
            await self.emit_ui(offer.action.payload, source="user", caption=offer.action.caption)
        elif ev.type == "suggestion_dismiss":
            self._pending_suggestion = None
        elif ev.type == "click_vehicle" and isinstance(p.get("id"), str):
            agg.push_history()
            agg.screen = agg.screen.model_copy(update={"overlay": "detail", "overlay_ids": [str(p["id"])],
                                                       "focused_id": str(p["id"])})
            self._last_user_event["overlay"] = now
        elif ev.type == "close_overlay":
            agg.screen = agg.screen.model_copy(update={"overlay": "none", "overlay_ids": [], "gallery_tab": None})
            self._last_user_event["overlay"] = now
        elif ev.type == "open_compare" and isinstance(ids := p.get("ids"), list):
            agg.push_history()
            agg.screen = agg.screen.model_copy(update={"overlay": "compare", "overlay_ids": list(ids)})
            self._last_user_event["overlay"] = now
        elif ev.type == "open_gallery" and isinstance(p.get("id"), str):
            tab = "exterior" if p.get("tab") == "exterior" else "interior"
            agg.push_history()
            agg.screen = agg.screen.model_copy(update={"overlay": "gallery", "overlay_ids": [str(p["id"])],
                                                       "gallery_tab": tab})
            self._last_user_event["overlay"] = now
        elif ev.type == "shortlist_toggle" and isinstance(p.get("id"), str):
            i = str(p["id"])
            agg.shortlist = [x for x in agg.shortlist if x != i] if i in agg.shortlist else [*agg.shortlist, i]
            await self.emit_ui(ShortlistSet(ids=agg.shortlist), source="user")
        await self.log("user_ui_event", {"type": ev.type, "payload": p, "cseq": ev.cseq},
                       key=self._event_key(ev.cseq))
        await self.inject_screen_note()
        await store.save_aggregate(agg)

    async def _on_viewport(self, p: dict[str, str | int | bool | list[str] | None]) -> None:
        """What the browser measured: the grid in order, the cars on screen, those cut off, and cars per row."""
        ids, part, grid, columns = p.get("ids"), p.get("part"), p.get("grid"), p.get("columns")
        rev = p.get("rev")  # which results the browser was showing when it measured
        if not isinstance(rev, int) or rev < self._results_seq:
            return  # sent before the latest results reached it: the old grid must not replace the new one
        if not (isinstance(ids, list) and isinstance(part, list) and isinstance(grid, list)
                and isinstance(columns, int) and 1 <= columns <= 8):
            return
        grid = grid[:MAX_GRID]
        await self.load_cards(grid)
        grid = [i for i in grid if i in self._cards]  # only cars that exist
        visible = [i for i in grid if i in ids]
        self.agg.screen = self.agg.screen.model_copy(update={
            "grid_ids": grid, "visible_ids": visible, "partial_ids": [i for i in visible if i in part],
            "columns": columns})
        self._measured.set()
        await self.inject_screen_note()  # not saved here: the browser sends it again on every connect

    def _event_key(self, cseq: int) -> str:
        return f"uievt:{self.agg.session_id}:{self._epoch}:{cseq}"

    async def on_user_search(self, msg: UISearch) -> None:
        """A filter control was used. Same operation as the assistant's, and the buyer's wins over one in flight."""
        if msg.cseq in self._cseq_seen:
            return
        self._cseq_seen.add(msg.cseq)
        self.last_activity = time.monotonic()
        self._last_user_event["grid"] = time.monotonic()  # before waiting: a tool in flight must see this as newer
        change = msg.delta.model_dump(mode="json", exclude_unset=True)
        async with self._state_lock:
            try:
                async with SessionLocal() as db:
                    done = await apply_search(db, self.agg, msg.delta, self.metered,
                                              semantic_enabled=get_settings().semantic_search_enabled)
            except ValueError:
                await self.log("manual_filter_rejected", {"change": str(change)[:200]})
                await self.notify("info", "That filter value isn't valid, so I left the results as they were.")
                return
            if msg.delta.clear_all:
                self.agg.profile = forget_needs(self.agg.profile)
            if self._pending_suggestion and isinstance(self._pending_suggestion.action.payload, SetResults):
                self._pending_suggestion = None  # an offer made before this change is out of date
            self._last_user_event["grid"] = time.monotonic()
            await self.emit_ui(done.action, source="user", user_cseq=msg.cseq)
        await self.log("user_ui_event", {"type": "search_change", "payload": change, "cseq": msg.cseq},
                       key=self._event_key(msg.cseq))
        await self.inject_screen_note()
        await store.save_aggregate(self.agg)

    # ------------------------------------------------------------------ model context: [screen] note
    def screen_note(self) -> str:
        a = self.agg
        names = {cid: f"{c.year} {c.make} {c.model} £{c.price_gbp:,} {c.colour}" for cid, c in self._cards.items()}
        total = a.last_total or len(a.screen.grid_ids)
        screen = a.screen
        short = {cid: f"{c.make} {c.model} {c.colour}" for cid, c in self._cards.items()}
        grid = "; ".join(f"#{n} {cid} {names[cid]}" for n, cid in enumerate(a.screen.grid_ids, 1) if cid in names)
        if screen.columns:
            parts = ["scroll: " + scroll_position(screen.grid_ids, screen.visible_ids, screen.partial_ids)]
            if rows := describe_rows(screen.grid_ids, screen.visible_ids, screen.columns, short, screen.partial_ids):
                parts.append(f"in view now: {rows}")
        else:
            parts = ["scroll: not measured yet"]
        parts.append(f"ALL cars in their grid ({len(a.screen.grid_ids)} of {total} matches), in order: "
                     f"{grid or 'none'}")
        if a.screen.overlay != "none":
            shown = ", ".join(f"{i} {names.get(i, '')}".strip() for i in a.screen.overlay_ids)
            parts.append(f"overlay: {a.screen.overlay}, left to right: {shown}"
                         + (f" tab={a.screen.gallery_tab}" if a.screen.gallery_tab else ""))
        if a.screen.focused_id:
            parts.append(f"focused: {a.screen.focused_id}")
        if a.shortlist:
            parts.append(f"shortlist: {a.shortlist}")
        parts.append(self.name_note())
        typing = self._mic_muted or self.mode == "text"
        parts.append("mic: OFF (text chat: the buyer types and reads your reply)" if typing else "mic: live")
        chips = [c["label"] for c in a.search.active_chips()]
        parts.append("filters: " + (", ".join(chips) or "none"))
        return "[screen] " + " | ".join(parts)

    def name_note(self) -> str:
        name = self.agg.profile.name
        return f"buyer name: {name}" if name else "buyer name: not given (do not call them by any name)"

    def buyer_words(self) -> tuple[list[str], str]:
        """Everything the buyer said, oldest first, and the assistant's line their latest message answered."""
        said = [i for i, c in enumerate(self._captions) if c["role"] == "user"]
        before = self._captions[: said[-1]] if said else []
        asked = next((f"{c['text']} {c.get('unheard', '')}" for c in reversed(before) if c["role"] == "assistant"), "")
        return [self._captions[i]["text"] for i in said], asked

    async def inject_screen_note(self) -> None:
        """Exactly ONE live [screen] note in the model's context: delete the old, add the new (ADR-0021)."""
        if self.sb is None or not self.sb.connected:
            return
        async with self._note_lock:  # two at once would leave an old note, with old numbers, in the model's context
            await self._replace_note(self.sb)

    async def _replace_note(self, sb: Sideband) -> None:
        await self.load_cards()
        text = self.screen_note()
        if text == self._last_note:
            return
        if self._note_id:
            await sb.send({"type": "conversation.item.delete", "item_id": self._note_id})
        self._note_n += 1
        self._note_id = f"screen{self._note_n}"
        self._last_note = text
        await sb.send({"type": "conversation.item.create", "item": {
            "id": self._note_id, "type": "message", "role": "system",
            "content": [{"type": "input_text", "text": text}]}})

    # ------------------------------------------------------------------ sideband events
    async def on_sideband_event(self, ev: dict[str, Any]) -> None:
        t = ev.get("type", "")
        ducking = get_settings().backchannel_ducking_enabled
        if t == "input_audio_buffer.speech_started":
            self.last_activity = time.monotonic()
            self._buyer_speaking = True
            self._words_in.clear()
            if ducking and (self._audio_playing or not self.responses.idle):
                self.overlap.begin()  # maybe only "mm-hmm": not a new turn until we know
            else:
                self.turn += 1
            await self.log("speech_started", {})
        elif t == "input_audio_buffer.speech_stopped":
            self._buyer_speaking = False
            if ducking:
                self.overlap.speech_stopped()
                if not self.overlap.pending:  # the provider no longer replies by itself
                    self.spawn(self.create_response(), "reply")
        elif t == "output_audio_buffer.started":
            self._audio_playing = True
        elif t in ("output_audio_buffer.stopped", "output_audio_buffer.cleared"):
            self._audio_playing = False
        elif t == "conversation.item.input_audio_transcription.failed":
            self._words_in.set()
            self.overlap.clear()
        elif t == "conversation.item.added":
            item = ev.get("item", {})
            if item_id := str(item.get("id") or ""):
                self._items.setdefault(item_id, (time.time_ns() // 1000, ev.get("previous_item_id")))
            self.handoff.item_added(item)
        elif t == "conversation.item.truncated":
            await self.on_truncated(str(ev.get("item_id") or ""), int(ev.get("audio_end_ms") or 0))
        elif t == "conversation.item.deleted":
            self.handoff.item_deleted(ev.get("item_id", ""))
        elif t == "response.output_item.added":
            item = ev.get("item", {})
            if item.get("type") == "function_call":
                self._tool_started[item.get("call_id", "")] = time.monotonic()
                self.spawn(self.activity(item.get("call_id", ""), item.get("name", ""), "running"), "activity")
                if item.get("name") == "update_search":
                    self.spawn(self.emit_ui(SearchPending(),
                                            tool_call_id=item.get("call_id")), "pending")
        elif t == "response.function_call_arguments.done":
            self._call_response[ev.get("call_id", "")] = ev.get("response_id", "")
            task = self.spawn(self.handle_function_call(ev.get("call_id", ""), ev.get("name", ""),
                                                        ev.get("arguments", "{}")), f"tool-{ev.get('name')}")
            self._turn_tools.setdefault(ev.get("response_id", ""), []).append(task)
        elif t == "conversation.item.input_audio_transcription.completed":
            text = (ev.get("transcript") or "").strip()
            if await self.overlap.transcribed(text):
                self.spawn(self.create_response(), "reply")
            if text:
                self.last_activity = time.monotonic()
                item_id = str(ev.get("item_id") or "")
                self._captions.append({"role": "user", "text": text})
                self._words_in.set()
                # Speech-to-speech: the agent hears the audio. This text is a separate transcription of it.
                payload: dict[str, Any] = {"text": text, "mode": "voice", "source": "asr", "item_id": item_id}
                if (confidence := _asr_confidence(ev.get("logprobs"))) is not None:
                    payload["confidence"] = confidence
                await self.log("user_utterance", payload, key=f"utt:{self.agg.session_id}:{item_id}",
                               item_id=item_id)
                self.spawn(self.guard_user_text(text, "voice"), "guard-input")
                self._note_intents(text)
            self._words_in.set()
        elif t == "session.updated":
            await self._enforce_locked_config(ev.get("session") or {})
        elif t == "response.created":
            self._current_response = str((ev.get("response") or {}).get("id") or "")
            self._response_turn[self._current_response] = self.turn
            self.responses.created()
        elif t == "response.done":
            resp = ev.get("response", {})
            if resp.get("status") == "cancelled":
                self._cancelled.add(str(resp.get("id") or ""))
            await self.on_response_done(resp)  # registers the tool follow-up before a deferred reply goes out
            if self.sb is not None:
                await self.responses.done(self.sb.send)
        elif t == "error":
            err = ev.get("error", {})
            log.warning("sideband.error", code=err.get("code"), message=str(err.get("message"))[:200])
            self.responses.rejected(str(err.get("code") or ""))
            await self.log("provider_error", {"code": err.get("code"), "message": str(err.get("message"))[:300]})

    async def _enforce_locked_config(self, live: dict[str, Any]) -> None:
        if self.locked is None or self.sb is None:
            return
        want, have = locked_view(self.locked), locked_view(live)
        drift = sorted(k for k, v in want.items() if v is not None and have.get(k) != v)
        if not drift:
            return
        self._drift_count += 1
        log.warning("session.config_drift", fields=drift, count=self._drift_count,
                    session_id=str(self.agg.session_id))
        await self.log("config_drift", {"fields": drift, "count": self._drift_count})
        if self._drift_count > MAX_DRIFT_REASSERTS:  # a client fighting the lock is tampering, not a config quirk
            await self.notify("ended", "This session was ended because of an unexpected configuration change.")
            await self.end("tampering")
            return
        await self.sb.send({"type": "session.update",
                            "session": {k: v for k, v in self.locked.items() if k != "model"}})

    async def on_response_done(self, resp: dict[str, Any]) -> None:
        rid, status = resp.get("id", ""), resp.get("status", "")
        self.last_activity = time.monotonic()  # listening to a reply is not being idle
        if tools := self._turn_tools.pop(rid, None):
            self._followups += 1
            self.spawn(self._follow_up(tools, reply=status != "cancelled"), "follow-up")
        if status in ("failed", "incomplete") or (status == "cancelled" and not resp.get("output")):
            await self.log("response_not_completed", {"status": status, "response_id": rid,
                                                      "details": str(resp.get("status_details"))[:300]},
                           key=f"respdone:{rid}")
        messages = [i for i in resp.get("output", []) if i.get("type") == "message"]
        audio_tokens = int(((resp.get("usage") or {}).get("output_token_details") or {}).get("audio_tokens") or 0)
        for item in messages:
            text = " ".join(c.get("transcript") or c.get("text") or "" for c in item.get("content", [])).strip()
            if text:
                item_id = str(item.get("id") or "")
                self._captions.append({"role": "assistant", "text": text, "item_id": item_id})
                payload = {"text": text, "response_id": rid, "item_id": item_id,
                           "interrupted": status == "cancelled"}
                if audio_tokens and len(messages) == 1:
                    payload["audio_ms"] = audio_tokens * transcript.AUDIO_MS_PER_TOKEN
                    self._audio_ms[item_id] = payload["audio_ms"]
                self._cut_caption(item_id)  # the cut can arrive before the reply is reported done
                await self.log("assistant_utterance", payload, key=f"asst:{rid}:{item_id}", item_id=item_id)
                if status != "cancelled":
                    self.spawn(self.check_output(text), "guard-output")
        if self._handoff_intent and not self._handoff_called and status != "cancelled":
            self.spawn(self.ensure_handoff(), "ensure-handoff")
        if (self._reset_pending and not tools and not self._followups and status != "cancelled"
                and self._response_turn.get(rid, self.turn) >= self.turn):
            self.spawn(self.ensure_reset(), "ensure-reset")
        usage = resp.get("usage")
        if usage:
            self.handoff.note_input_tokens(int(usage.get("input_tokens") or 0))
        if usage and rid:
            u = await self.metered.record_realtime_usage(self.agg.session_id, rid, usage, self.model)
            # Budget = billable tokens. Cached prompt tokens are re-read on every response (a 2-minute chat hit the
            # 60k cap on 49k cached tokens and the wrap-up logic then spoke unprompted).
            billable = u.total_tokens - min(u.input_cached, u.input_text + u.input_audio)
            await self.spend(billable, u.cost)

    async def on_truncated(self, item_id: str, heard_ms: int) -> None:
        """The buyer talked over a reply: record how much of it was actually played (ADR-0035). This can happen
        after the reply was reported done, because audio is generated faster than it is spoken."""
        if not item_id:
            return
        self._heard_ms[item_id] = heard_ms
        self._cut_caption(item_id)
        await self.log("assistant_truncated", {"item_id": item_id, "heard_ms": heard_ms},
                       key=f"trunc:{self.agg.session_id}:{item_id}:{heard_ms}")

    def _cut_caption(self, item_id: str) -> None:
        """Keep the in-memory transcript (snapshots, guard context) to what was heard."""
        if item_id not in self._heard_ms:
            return
        for c in self._captions:
            if c.get("item_id") == item_id and "unheard" not in c:
                heard = transcript.heard_estimate(c["text"], self._heard_ms[item_id], self._audio_ms.get(item_id))
                if heard != c["text"]:
                    c["unheard"] = c["text"][len(heard):].strip()
                    c["text"] = f"{heard} {transcript.CUT}".strip()

    # ------------------------------------------------------------------ tools
    async def _follow_up(self, tools: list[asyncio.Task[Any]], reply: bool) -> None:
        """ONE reply per model response, after all its tool calls. One response.create per tool made the model answer
        the same turn several times (and raised conversation_already_has_active_response)."""
        try:
            await asyncio.gather(*tools, return_exceptions=True)
            with contextlib.suppress(TimeoutError):  # after a search, reply once the browser has seen the result
                await asyncio.wait_for(self._measured.wait(), timeout=MEASURE_WAIT_S)
            self._measured.set()
            await self.inject_screen_note()
            if reply and not self._buyer_speaking:  # interrupted or talking: their new turn gets its own response
                await self.create_response()
        finally:
            self._followups -= 1

    async def handle_function_call(self, call_id: str, name: str, args_json: str) -> None:
        if call_id in self._handled_calls:  # at-least-once delivery -> idempotent
            return
        self._handled_calls.add(call_id)
        started = self._tool_started.pop(call_id, time.monotonic())
        output = await self.execute_tool(call_id, name, args_json, started)
        if self.sb is None:
            return
        await self.sb.send({"type": "conversation.item.create", "item": {
            "type": "function_call_output", "call_id": call_id, "output": json.dumps(output, ensure_ascii=False)}})

    async def execute_tool(
        self, call_id: str, name: str, args_json: str, started: float | None = None
    ) -> dict[str, Any]:
        """Run one tool: validate -> execute -> UI actions (conflict rule) -> events -> log -> persist.
        Shared by voice (sideband) and text mode (Agents SDK), so behaviour is identical in both."""
        started = started if started is not None else time.monotonic()
        await self.activity(call_id, name, "running")
        ok = False
        try:
            async with self._state_lock:
                output = await self._execute_tool(call_id, name, args_json, started)
            ok = "error" not in output
            return output
        finally:
            await self.activity(call_id, name, "done" if ok else "failed")

    def _superseded(self, call_id: str) -> bool:
        """The buyer talked over the reply that asked for this tool: offer its screen change, don't force it."""
        rid = self._call_response.get(call_id, "")
        return rid in self._cancelled and self._response_turn.get(rid, self.turn) < self.turn

    async def _execute_tool(self, call_id: str, name: str, args_json: str, started: float) -> dict[str, Any]:
        if name in ("shortlist_add", "update_search", "update_buyer_profile"):
            with contextlib.suppress(TimeoutError):  # speech is transcribed alongside the reply, not before it
                await asyncio.wait_for(self._words_in.wait(), timeout=TRANSCRIPT_WAIT_S)
        if self._reset_pending and name == "update_search":
            args_json = _with_clear_all(args_json)
        elif self._reset_pending and name == "update_buyer_profile":
            # clear first, so what they say now lands on a clean search instead of being wiped after it
            self._reset_pending = False
            await self._execute_tool(f"{call_id}-reset", "update_search", '{"clear_all": true}', started)
        before = self.agg.screen.model_copy(deep=True)
        held = (self.agg.search, list(self.agg.last_result_ids), self.agg.last_total)
        outcome: ToolOutcome
        attempt = (self.turn, name)
        try:
            if (self.turn, f"{name}:gave-up") in self._timeouts:
                raise TimeoutError
            buyer_lines, ava_said = self.buyer_words()
            async with SessionLocal() as db:
                ctx = ToolContext(db=db, agg=self.agg, metered=self.metered, tool_call_id=call_id,
                                  semantic_enabled=get_settings().semantic_search_enabled,
                                  buyer_lines=buyer_lines, ava_said=ava_said)
                outcome = await asyncio.wait_for(registry.run(name, args_json, ctx), timeout=TOOL_TIMEOUT_S)
        except TimeoutError:  # the model may try once more in this turn; after that the tool is not run again
            if attempt in self._timeouts:
                self._timeouts.add((self.turn, f"{name}:gave-up"))
                advice = "This is not working right now. Do NOT call it again; apologise briefly and carry on."
            else:
                self._timeouts.add(attempt)
                advice = "It took too long. You may retry once."
            outcome = ToolOutcome(name, False, {"error": advice}, None, "timeout", int(TOOL_TIMEOUT_S * 1000), {})
        except Exception as e:  # noqa: BLE001
            log.exception("tool.crashed", tool=name)
            outcome = ToolOutcome(name, False, {"error": "Internal error. Apologise briefly and continue."},
                                  None, f"crash:{type(e).__name__}", 0, {})

        ui_modes: list[dict[str, str]] = []
        output = dict(outcome.output)
        if outcome.result:
            for payload in outcome.result.ui_actions:
                mode = await self.emit_ui(payload, source="agent", tool_call_id=call_id, started_at=started,
                                          caption=self._caption_for(payload, outcome),
                                          superseded=self._superseded(call_id))
                ui_modes.append({"type": getattr(payload, "type", "?"), "mode": mode})
                if mode == "suggest":  # the user's view wins; offer instead of replacing (UI Protocol rule 5)
                    self._pending_suggestion = Suggestion(UIAction.model_validate({
                        "session_id": str(self.agg.session_id), "seq": self.agg.seq, "source": "agent",
                        "payload": payload.model_dump(), "caption": self._caption_for(payload, outcome)}),
                        self.agg.screen.model_copy(deep=True), self.agg.search, list(self.agg.last_result_ids),
                        self.agg.last_total)
                    self.agg.screen = before
                    if isinstance(payload, SetResults):  # the controls did not change, so neither does the search
                        self.agg.search, self.agg.last_result_ids, self.agg.last_total = held
                    output["ui_note"] = ("The user is busy on that part of the screen, so your change was "
                                         "offered as a suggestion they can accept. Mention it briefly.")
            for tool_event in outcome.result.events:
                await self._handle_tool_event(tool_event)
        await self.log("tool_call", {
            "name": name, "args": outcome.args, "ok": outcome.ok, "error": outcome.error,
            "latency_ms": outcome.latency_ms, "result": _summarise(output), "ui": ui_modes,
            "retrieval": (outcome.result.trace.get("retrieval") if outcome.result else None),
        }, key=f"tool:{call_id}")
        await store.save_aggregate(self.agg)
        if name == "update_search" and outcome.ok:
            self._reset_pending = False
        if name == "request_human_handoff" and outcome.ok:
            self._handoff_called = True
        self._known_numbers |= collect_numbers(output)  # facts for the spoken-number check
        self.tool_trace.append({"name": name, "args": outcome.args, "ok": outcome.ok, "error": outcome.error,
                                "ui": ui_modes, "latency_ms": outcome.latency_ms,
                                "confidence": output.get("confidence"), "total": output.get("total"),
                                "filters": output.get("filters") or output.get("search_filters_now"),
                                "numbers": sorted(collect_numbers(output))[:80]})
        return output

    def _caption_for(self, payload: BaseModel, outcome: ToolOutcome) -> str | None:
        if isinstance(payload, SetResults):
            found = f"{payload.total} cars" if payload.total else "No exact matches"
            view = payload.search
            labels = SearchState(filters=view.filters, query=view.query).active_chips()
            return " · ".join([f"✦ {found}", *(c["label"] for c in labels[:4])])
        if isinstance(payload, OpenCompare):
            return "✦ Comparing " + " vs ".join(payload.ids)
        if isinstance(payload, OpenGallery):
            return f"✦ {payload.tab.title()} photos"
        if isinstance(payload, OpenDetail):
            return f"✦ Showing {payload.id}"
        return None

    async def _handle_tool_event(self, e: dict[str, Any]) -> None:
        kind = e.get("kind")
        if kind == "demand_gap":
            await store.upsert_demand_gap(self.agg.tenant_id, self.agg.session_id, str(e.get("raw_text", "")),
                                          str(e.get("gap_kind", "no_match")), dict(e.get("filters") or {}))
        await self.log(str(kind), {k: v for k, v in e.items() if k != "kind"})

    # ------------------------------------------------------------------ conversation control
    @property
    def greeted(self) -> bool:
        return self._greeted

    def skip_greeting(self) -> None:
        self._greeted = True

    async def greet(self) -> None:
        if self._greeted:
            return
        if self.sb is None:
            self._greet_wanted = True  # the control channel is still connecting
            return
        self._greeted = True
        p = self.agg.tenant.get("persona", {}).get("name", "Ava")
        if self.resumed or self.agg.profile.name:
            ins = (f"The buyer is returning after a break. Welcome them back warmly in one sentence and "
                   f"pick up where you left off using the [screen] note. You are {p}; do not re-introduce yourself.")
        else:
            ins = (f"Greet the buyer now. Say hello, that you are {p}, the car specialist at "
                   f"{self.agg.tenant.get('name')}, then ask their name. Two short sentences.")
        await self.inject_screen_note()
        await self.create_response(ins)

    async def guard_user_text(self, text: str, mode: str) -> tuple[bool, str | None]:
        """Layer 4 + 6. Returns (allowed, canned_reply). Voice: async, cancels a bad reply; text: blocks."""
        self._known_numbers |= collect_numbers(text)  # numbers the buyer said are legitimate to repeat
        last_assistant = next((c["text"] for c in reversed(self._captions) if c["role"] == "assistant"), "")
        verdict = await guard_engine.evaluate(self.metered, text, self.agg.session_id, context=last_assistant)
        self.last_guard = {"kind": verdict.kind, "source": verdict.source}
        if verdict.ok:
            await self._remember_name(text)
            return True, None
        strikes = await store.add_strike(self.agg.session_id)
        action = policy.action_for(verdict.kind, strikes)
        await store.add_security_event(self.agg.session_id, verdict.kind, text, action, strikes)
        await self.log("guard_event", {"kind": verdict.kind, "action": action, "strike": strikes,
                                       "source": verdict.source, "confidence": verdict.confidence,
                                       "excerpt": text[:120]})
        log.warning("guard.flagged", kind=verdict.kind, action=action, strike=strikes,
                    session_id=str(self.agg.session_id))
        if action == "end":
            await self.notify("ended", policy.CANNED_END)
            await self.end("policy")
            return False, policy.CANNED_END
        if action == "redirect":
            if mode == "voice":
                await self.create_response(policy.redirect_text(verdict.kind), interrupt=True)
            return mode != "text", policy.canned_reply(verdict.kind)
        return True, None  # "log": the persona prompt already redirects politely

    async def _remember_name(self, text: str) -> None:
        name, old = stated_name(text), self.agg.profile.name
        if not name or name == old:
            return
        self.agg.profile = self.agg.profile.model_copy(update={"name": name})
        await self.log("profile_update", {"field": "name", "old": old, "new": name})
        await store.save_aggregate(self.agg)

    def _note_intents(self, text: str) -> None:
        self._handoff_intent = policy.wants_handoff(text)
        self._handoff_called = False
        # only ever set here: speech can split "reset everything" and "just red cars" into two turns
        self._reset_pending = self._reset_pending or wants_reset(text)

    async def ensure_reset(self) -> None:
        """The buyer asked to start over and the model answered without clearing anything: code clears it."""
        if not self._reset_pending:
            return
        await self.execute_tool(f"forced-{uuid.uuid4().hex[:8]}", "update_search", '{"clear_all": true}')
        self._reset_pending = False
        await self.log("guard_event", {"kind": "forced_reset", "action": "cleared_search"})
        await self.inject_screen_note()

    async def ensure_handoff(self) -> None:
        """The assistant must never claim a form/screen change that did not happen: if the buyer clearly asked for a
        human or a test drive and the model did not call the tool, the server opens the form (code owns the screen)."""
        if not self._handoff_intent or self._handoff_called:
            return
        self._handoff_intent = False
        self._handoff_called = True
        last_user = next((c["text"] for c in reversed(self._captions) if c["role"] == "user"), "callback requested")
        await self.execute_tool(f"forced-{uuid.uuid4().hex[:8]}", "request_human_handoff",
                                json.dumps({"reason": last_user[:180]}))
        await self.log("guard_event", {"kind": "forced_handoff", "action": "opened_form"})

    async def check_output(self, text: str) -> None:
        """Layer 5: every price the assistant states must match tool data or a number the buyer said."""
        if self._corrections >= 2 or not (bad := self.wrong_prices(text)):
            return
        await self.record_violation(bad, text)
        await self.create_response(
            f"You just quoted {', '.join(f'£{b:,}' for b in bad)}, which does not match our data. Briefly correct "
            "yourself: only use prices from tool results or the [screen] note, or call get_vehicle_details.")

    def wrong_prices(self, text: str) -> list[int]:
        return unsupported_prices(text, self._known_numbers) if self._known_numbers else []

    async def record_violation(self, bad: list[int], text: str) -> None:
        self._corrections += 1
        await store.add_security_event(self.agg.session_id, "output_violation",
                                       f"stated {bad}; text: {text[:200]}", "corrected", self._corrections)
        await self.log("guard_event", {"kind": "output_violation", "action": "corrected", "amounts": bad})
        log.warning("guard.output_violation", amounts=bad, session_id=str(self.agg.session_id))

    async def create_response(self, instructions: str | None = None, interrupt: bool = False) -> None:
        """Ask the model to speak/answer, never colliding with an active response.
        interrupt=True is the typed equivalent of barge-in: cancel what Ava is saying, then respond."""
        if self.sb is None:
            return
        # mic off = a text chat: the buyer reads the reply, Ava stays silent
        await self.responses.request(self.sb.send, instructions, self._mic_muted, interrupt)

    def seen_message(self, message_id: str | None) -> bool:
        """A retried POST of the same typed message must not be answered twice."""
        if not message_id:
            return False
        if message_id in self._message_ids:
            return True
        self._message_ids.add(message_id)
        return False

    async def send_text(self, text: str, message_id: str | None = None) -> bool:
        """Typed input into the SAME Realtime session (mic denied / user prefers typing)."""
        if self.sb is None and not self.ending:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._sideband_ready.wait(), timeout=SIDEBAND_WAIT_S)
        if self.sb is None or not self.sb.connected:
            return False
        self.last_activity = time.monotonic()
        self.turn += 1
        self._captions.append({"role": "user", "text": text})
        self._words_in.set()
        await self.log("user_utterance", {"text": text, "mode": "text"},
                       key=f"utt:{self.agg.session_id}:{message_id}" if message_id else None)
        allowed, canned = await self.guard_user_text(text, "text")
        if not allowed:
            if canned and not self.ending:  # blocked before the model: still answer, never go silent
                await self.create_response(
                    f"Say exactly this to the buyer and nothing else: {canned}", interrupt=True)
            return True  # the strike/redirect is recorded
        self._note_intents(text)
        await self.sb.send({"type": "conversation.item.create", "item": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}})
        await self.create_response(interrupt=True)
        return True

    async def spend(self, tokens: int, cost: float) -> None:
        """Add to this conversation's totals and enforce both caps (tokens and dollars). Voice and text."""
        totals = await store.add_tokens(self.agg.session_id, tokens, cost)
        s = get_settings()
        frac = max(totals.get("total", 0) / max(s.session_token_budget, 1),
                   totals.get("cost_micro_usd", 0) / 1_000_000 / max(s.session_budget_usd, 0.01))
        if frac >= 1.0:
            await self.notify("ended", "You've reached this session's limit. You can keep browsing the cars.")
            await self.end("budget")
        elif frac >= WRAP_UP_AT and not self._wrapped_up and self.sb is not None:
            self._wrapped_up = True
            await self.notify("budget_warning", "This conversation is nearly at its limit.")
            await self.sb.send({"type": "conversation.item.create", "item": {
                "type": "message", "role": "system", "content": [{"type": "input_text", "text":
                    "[limit] This session is almost at its limit. In your next reply only, wrap up politely: "
                    "summarise the shortlist and offer a callback. Do this ONCE; never repeat it later."}]}})

    async def notify(self, kind: str, message: str) -> None:
        await self.emit_ui(Notice.model_validate({"kind": kind, "message": message}), source="system")

    async def on_ai_drop(self, reason: str) -> None:
        """The control channel is gone. The fallback ladder: reconnect once, then carry on by text, then browse."""
        if self.ending or self.rotating or self.ai_down:
            return
        self.ai_down = True
        log.warning("sideband.dropped", reason=reason[:200], session_id=str(self.agg.session_id))
        await self.log("ai_drop", {"reason": reason[:300]})
        if await store.count_events(self.agg.session_id, "ai_drop") <= 1:  # counted in the database: survives resumes
            self.rotating, self._rotate_at = True, time.monotonic()
            notice = ("rotate", "The voice connection dropped. Reconnecting.")
        elif get_settings().text_fallback_enabled:
            notice = ("to_text", "Voice keeps dropping, so we'll carry on by text.")
        else:
            notice = ("degraded", "Voice connection lost. You can keep browsing.")
        if not self.sockets:
            self._undelivered = notice
        await self.notify(*notice)

    async def _interrupt(self) -> None:
        """Real speech over a reply, decided by us (backchannel ducking): cancel it and silence queued audio."""
        self.turn += 1
        if self.sb is None:
            return
        if not self.responses.idle:
            await self.sb.send({"type": "response.cancel"})
        await self.sb.send({"type": "output_audio_buffer.clear"})

    async def _watch(self) -> None:
        s = get_settings()
        while not self.ending:
            await asyncio.sleep(5)
            now = time.monotonic()
            elapsed = now - self.started
            if self.rotating:
                if now - self._rotate_at > ROTATE_CLIENT_S:
                    await self.end("rotated")
            elif now - self.last_activity > s.session_idle_seconds:
                await self.notify("paused", "Paused after a quiet spell. Resume whenever you're ready.")
                await self.end("idle")
            elif elapsed > s.session_max_seconds and self.mode == "voice":
                if self.quiet() or elapsed > s.session_max_seconds + ROTATE_QUIET_GRACE_S:
                    await self.rotate()
            elif elapsed > s.session_max_seconds:
                await self.notify("paused", "This chat paused itself. Resume to carry on.")
                await self.end("timeout")
            elif self.mode == "voice" and self.quiet() and self.handoff.due(now):
                self.spawn(self.handoff.run(), "handoff")
            if self.sockets and not self.ending:
                await store.touch_lease(self.agg.session_id, LEASE_S)

    def quiet(self) -> bool:
        """No response in flight, no tool turn pending, buyer not mid-sentence."""
        return self.responses.idle and not self._followups and not self._turn_tools and not self._buyer_speaking

    async def rotate(self) -> None:
        """One Realtime call lasts at most 60 minutes: bring the notes up to date, then ask the browser to open a
        follow-on session seeded from durable state (ADR-0020, ADR-0030)."""
        if self.rotating or self.ending:
            return
        self.rotating, self._rotate_at = True, time.monotonic()
        await self.handoff.refresh_notes()  # on failure the follow-on session still gets profile + last turns
        log.info("session.rotating", session_id=str(self.agg.session_id))
        await self.log("session_rotating", {})
        await self.notify("rotate", "Refreshing the voice connection. One moment.")

    async def end(self, reason: str) -> None:
        if self.ending:  # someone else is ending it: wait, so a resume never races the teardown
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._ended.wait(), timeout=10)
            return
        self.ending = True
        self.overlap.clear()
        try:
            await self._end(reason)
        finally:
            self._ended.set()

    async def _end(self, reason: str) -> None:
        log.info("session.ended", reason=reason, session_id=str(self.agg.session_id))
        await self.log("session_ended", {"reason": reason})
        if self.call_id:
            try:
                await self.metered.hangup_call(self.call_id)
            except Exception:  # noqa: BLE001
                log.warning("hangup.failed", session_id=str(self.agg.session_id))
        if self.sb:
            await self.sb.close()
        await store.save_aggregate(self.agg)
        await store.end_session_row(self.agg.session_id, reason)
        for ws in list(self.sockets):
            with contextlib.suppress(Exception):
                await ws.close(code=1000)
        self.sockets.clear()
        for t in list(self._tasks):
            t.cancel()
        if self._watchdog and self._watchdog is not asyncio.current_task():
            self._watchdog.cancel()
        if runtimes.get(self.agg.session_id) is self:  # a resumed connection reuses the id
            runtimes.pop(self.agg.session_id, None)


def _with_clear_all(args_json: str) -> str:
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError:
        return args_json  # let the registry report it to the model
    return json.dumps({**args, "clear_all": True}) if isinstance(args, dict) else args_json


def _asr_confidence(logprobs: Any) -> float | None:
    """Mean token probability of the transcription, 0-1."""
    values = [float(t["logprob"]) for t in logprobs or [] if isinstance(t, dict) and "logprob" in t]
    return round(math.exp(sum(values) / len(values)), 2) if values else None


def _summarise(out: dict[str, Any]) -> dict[str, Any]:
    """Compact version of the model-facing result for the event log / admin (not the full payload)."""
    s = json.dumps(out, ensure_ascii=False)
    return out if len(s) < 1500 else {"truncated": s[:1500]}


runtimes: dict[uuid.UUID, SessionRuntime] = {}
