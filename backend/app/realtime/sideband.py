"""Sideband connection attached to an existing Realtime call (ADR-0002).

Uses the OFFICIAL openai SDK (`client.realtime.connect(call_id=...)`): typed events, automatic reconnection with
backoff, queueing. Audio never passes through here; only control events (tool calls, transcripts, usage).
Connection loss (after the SDK's retries) is reported to the runtime, which degrades, never hangs.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from openai import AsyncOpenAI
from openai.resources.realtime.realtime import AsyncRealtimeConnection, AsyncRealtimeConnectionManager

log = structlog.get_logger()

EventHandler = Callable[[dict[str, Any]], Awaitable[None]]
DropHandler = Callable[[str], Awaitable[None]]


class Sideband:
    def __init__(self, client: AsyncOpenAI, call_id: str, on_event: EventHandler, on_drop: DropHandler) -> None:
        self.call_id = call_id
        self._client = client
        self._on_event = on_event
        self._on_drop = on_drop
        self._mgr: AsyncRealtimeConnectionManager | None = None
        self._conn: AsyncRealtimeConnection | None = None
        self._task: asyncio.Task[None] | None = None
        self._closing = False

    @property
    def connected(self) -> bool:
        return self._conn is not None and not self._closing

    async def start(self) -> None:
        # max_retries/backoff are handled by the SDK (the call may need a moment before it can be attached).
        self._mgr = self._client.realtime.connect(call_id=self.call_id, max_retries=4, initial_delay=0.4,
                                                  max_delay=3.0)
        self._conn = await self._mgr.__aenter__()
        self._task = asyncio.create_task(self._read_loop(), name=f"sideband-{self.call_id[:8]}")

    async def send(self, event: dict[str, Any]) -> bool:
        if not self.connected or self._conn is None:
            return False
        try:
            await self._conn.send(event)  # type: ignore[arg-type]
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("sideband.send_failed", error=repr(e)[:200], type=event.get("type"))
            return False

    async def _read_loop(self) -> None:
        reason = "closed"
        try:
            assert self._conn is not None
            async for event in self._conn:
                try:
                    await self._on_event(event.model_dump(mode="json", exclude_unset=True))
                except Exception:  # noqa: BLE001 - one bad event must not kill the session
                    log.exception("sideband.handler_failed", type=getattr(event, "type", "?"))
        except Exception as e:  # noqa: BLE001
            reason = repr(e)
        finally:
            if not self._closing:
                self._closing = True
                await self._on_drop(reason)

    async def close(self) -> None:
        self._closing = True
        if self._mgr is not None:
            with contextlib.suppress(Exception):
                await self._mgr.__aexit__(None, None, None)
        if self._task and not self._task.done() and self._task is not asyncio.current_task():
            self._task.cancel()
