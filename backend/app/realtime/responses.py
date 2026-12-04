"""Single-flight `response.create` (ADR-0034).

The Realtime API allows ONE active response per conversation, and four code paths (tool follow-up, guard redirect,
price correction, greeting) plus the server's own VAD can all ask for one. This is the only place that sends it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import structlog

log = structlog.get_logger()

IDLE_TIMEOUT_S = 4.0
COLLISION = "conversation_already_has_active_response"

Send = Callable[[dict[str, Any]], Awaitable[Any]]


@dataclass
class _Request:
    event: dict[str, Any]
    turn: int
    generic: bool  # a plain "reply now": pointless once the buyer has started a newer turn


class ResponseScheduler:
    def __init__(self, turn: Callable[[], int]) -> None:
        self._turn = turn
        self._lock = asyncio.Lock()
        self._idle = asyncio.Event()
        self._idle.set()
        self._active = False  # the provider confirmed a response and has not finished it
        self._unacked: _Request | None = None  # sent, no response.created yet
        self._deferred: _Request | None = None  # latest wins: sent when the active response finishes

    @property
    def idle(self) -> bool:
        return self._idle.is_set() and self._deferred is None

    async def request(self, send: Send, instructions: str | None, text_only: bool, interrupt: bool) -> None:
        response: dict[str, Any] = {"instructions": instructions} if instructions else {}
        if text_only:
            response["output_modalities"] = ["text"]
        event = {"type": "response.create", **({"response": response} if response else {})}
        req = _Request(event, self._turn(), instructions is None)
        if interrupt and not self._idle.is_set():
            await send({"type": "response.cancel"})
            await send({"type": "output_audio_buffer.clear"})  # stop audio already queued to the browser
        async with self._lock:
            try:
                await asyncio.wait_for(self._idle.wait(), timeout=IDLE_TIMEOUT_S)
            except TimeoutError:
                log.warning("response.idle_timeout", active=self._active)
                if self._active:  # sending now would be rejected: wait for response.done instead
                    self._deferred = req
                    return
            await self._send(send, req)

    async def _send(self, send: Send, req: _Request) -> None:
        # Busy from the moment of sending, not from response.created: that gap let two callers both send.
        self._idle.clear()
        self._unacked = req
        if await send(req.event) is False:
            self._unacked = None
            self._idle.set()

    def created(self) -> None:
        self._active, self._unacked = True, None
        self._idle.clear()

    async def done(self, send: Send) -> None:
        self._active = False
        self._idle.set()
        req, self._deferred = self._deferred, None
        if req is None or (req.generic and req.turn != self._turn()):
            return
        async with self._lock:
            if self._idle.is_set():
                await self._send(send, req)
            else:
                self._deferred = req

    def rejected(self, code: str) -> None:
        """A provider error. A collision means another response (usually VAD's) won: keep ours for afterwards."""
        if self._unacked is None:
            return
        if code == COLLISION:
            self._deferred, self._active = self._unacked, True
        else:
            self._idle.set()
        self._unacked = None
