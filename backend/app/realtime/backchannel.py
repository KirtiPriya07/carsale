"""Backchannel or interruption? (flag BACKCHANNEL_DUCKING_ENABLED, off by default.)

Provider VAD cancels a reply on any sound, so "mm-hmm" or a cough cuts Ava off. With the flag on, talking over a
reply only ducks the volume in the browser; the reply is cancelled when the speech lasts, or its transcript says
something. The cost: a real interruption is acted on a beat later.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable

SUSTAINED_S = 1.5  # still talking after this long is not a backchannel
_FILLERS = frozenset({
    "mm", "mmm", "hm", "hmm", "mhm", "uh", "huh", "uhuh", "yeah", "yep", "ok", "okay", "right", "sure", "cool",
    "nice", "great", "oh", "ah", "i", "see", "got", "it",
})


def is_backchannel(text: str) -> bool:
    words = re.findall(r"[a-z]+", text.lower())
    return len(words) <= 3 and all(w in _FILLERS for w in words)


class Overlap:
    """The buyer making a sound while a reply is being heard, until we know whether it was an interruption."""

    def __init__(self, interrupt: Callable[[], Awaitable[None]]) -> None:
        self._interrupt = interrupt
        self._timer: asyncio.Task[None] | None = None
        self.pending = False

    def begin(self) -> None:
        self.clear()
        self.pending = True
        self._timer = asyncio.create_task(self._sustained())

    def speech_stopped(self) -> None:
        self._stop_timer()

    async def transcribed(self, text: str) -> bool:
        """True when the words turn the overlap into a real interruption."""
        if not self.pending:
            return False
        self.clear()
        if is_backchannel(text):
            return False
        await self._interrupt()
        return True

    def clear(self) -> None:
        self._stop_timer()
        self.pending = False

    def _stop_timer(self) -> None:
        if self._timer and self._timer is not asyncio.current_task():
            self._timer.cancel()
        self._timer = None

    async def _sustained(self) -> None:
        await asyncio.sleep(SUSTAINED_S)
        self.pending = False  # decided: speech_stopped now asks for a reply like any other turn
        await self._interrupt()
