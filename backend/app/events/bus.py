"""In-process typed event bus (ADR-0019). Subscribers are independent and idempotent: a slow Langfuse exporter
never blocks the UI. Production swap: Redis Streams / Kafka behind the same interface."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any

import structlog

log = structlog.get_logger()

DURABLE_TIMEOUT_S = 3.0


@dataclass
class Event:
    session_id: uuid.UUID
    kind: str  # user_utterance | assistant_utterance | tool_call | ui_action | user_ui_event | profile_update | ...
    payload: dict[str, Any]
    key: str  # idempotency key (UNIQUE in session_events)
    position: int = field(default_factory=lambda: time.time_ns() // 1000)  # conversation order, microseconds
    item_id: str | None = None
    previous_item_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


Handler = Callable[[Event], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._handlers: list[Handler] = []
        self._durable: list[Handler] = []
        self._tasks: set[asyncio.Task[None]] = set()

    def subscribe(self, handler: Handler, durable: bool = False) -> None:
        """`durable` consumers (the event log) are awaited, so what happened is on disk before we carry on.
        They must be idempotent: a failed write is tried once more."""
        (self._durable if durable else self._handlers).append(handler)

    async def publish(self, event: Event) -> None:
        for d in self._durable:
            write = self._spawn(self._safe(d, event, attempts=2))
            done, _ = await asyncio.wait({write}, timeout=DURABLE_TIMEOUT_S)
            if not done:  # stop waiting, never cancel: a stalled database must not hang a conversation or lose a line
                log.warning("bus.durable_slow", kind=event.kind, key=event.key)
        for h in self._handlers:
            self._spawn(self._safe(h, event))

    def _spawn(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        t = asyncio.create_task(work)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return t

    async def _safe(self, h: Handler, event: Event, attempts: int = 1) -> None:
        for attempt in range(1, attempts + 1):
            try:
                await h(event)
                return
            except Exception:  # noqa: BLE001 - a bad consumer must never break the conversation
                log.exception("bus.handler_failed", handler=getattr(h, "__name__", "?"), kind=event.kind,
                              key=event.key, attempt=attempt)

    async def drain(self) -> None:
        """Wait for in-flight handlers (tests, graceful shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)


bus = EventBus()
