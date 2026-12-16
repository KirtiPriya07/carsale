import asyncio
import uuid

from app.events import bus as bus_module
from app.events.bus import Event, EventBus


def _event() -> Event:
    return Event(session_id=uuid.uuid4(), kind="session_ended", payload={}, key="k1")


async def test_slow_durable_write_is_not_cancelled(monkeypatch):
    monkeypatch.setattr(bus_module, "DURABLE_TIMEOUT_S", 0.01)
    release, written = asyncio.Event(), []

    async def slow(e: Event) -> None:
        await release.wait()
        written.append(e.key)

    bus = EventBus()
    bus.subscribe(slow, durable=True)
    await bus.publish(_event())  # returns although the write is still running
    assert written == []
    release.set()
    await bus.drain()
    assert written == ["k1"]


async def test_failed_durable_write_is_retried_once():
    calls = []

    async def flaky(e: Event) -> None:
        calls.append(e.key)
        if len(calls) == 1:
            raise RuntimeError("statement timeout")

    bus = EventBus()
    bus.subscribe(flaky, durable=True)
    await bus.publish(_event())
    assert calls == ["k1", "k1"]
