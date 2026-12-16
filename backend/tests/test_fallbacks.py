"""Fallback ladder, tool retry cap, backchannels, ledger outage."""

from __future__ import annotations

import asyncio

import httpx
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.main import app
from app.realtime import backchannel, session_service
from app.realtime import persistence as store
from app.realtime import runtime as runtime_module
from app.realtime.backchannel import is_backchannel
from app.usage import ledger
from tests.test_config_lock import _runtime


def _quiet(rt, monkeypatch):
    notices: list[str] = []

    async def noop(*a, **k):
        return None

    async def notify(kind, message):
        notices.append(kind)

    rt.log, rt.notify = noop, notify
    monkeypatch.setattr(store, "save_aggregate", noop)
    return notices


async def test_first_drop_reconnects_and_second_falls_back_to_text(monkeypatch):
    seen = iter([1, 2])

    async def count(*a):
        return next(seen)

    monkeypatch.setattr(store, "count_events", count)
    for expected in ("rotate", "to_text"):
        rt, _, _ = _runtime()
        notices = _quiet(rt, monkeypatch)
        await rt.on_ai_drop("gone")
        await rt.on_ai_drop("gone again")
        assert notices == [expected]


async def test_a_tool_that_times_out_twice_in_a_turn_is_not_run_a_third_time(monkeypatch):
    ran = []

    async def slow(*a, **k):
        ran.append(1)
        await asyncio.sleep(1)

    monkeypatch.setattr(runtime_module, "TOOL_TIMEOUT_S", 0.01)
    monkeypatch.setattr(runtime_module.registry, "run", slow)
    rt, _, _ = _runtime()
    _quiet(rt, monkeypatch)
    rt.activity = rt.log
    first = await rt.execute_tool("c1", "update_search", "{}")
    second = await rt.execute_tool("c2", "update_search", "{}")
    third = await rt.execute_tool("c3", "update_search", "{}")
    assert "retry once" in first["error"] and "Do NOT" in second["error"] and "Do NOT" in third["error"]
    assert len(ran) == 2
    rt.turn += 1  # a new buyer turn starts clean
    await rt.execute_tool("c4", "update_search", "{}")
    assert len(ran) == 3


def test_backchannels():
    assert all(is_backchannel(t) for t in ("Mm-hmm.", "yeah, okay", "uh huh", "", "I see"))
    assert not any(is_backchannel(t) for t in ("stop", "no, the red one", "okay show me diesels", "wait"))


async def test_only_real_speech_over_a_reply_cancels_it(monkeypatch):
    monkeypatch.setattr(get_settings(), "backchannel_ducking_enabled", True)
    for words, cancels in (("mm-hmm", False), ("actually show me diesels", True)):
        rt, sb, _ = _runtime()
        _quiet(rt, monkeypatch)
        rt.spawn(asyncio.sleep(0))
        rt._audio_playing = True
        await rt.on_sideband_event({"type": "input_audio_buffer.speech_started"})
        await rt.on_sideband_event({"type": "input_audio_buffer.speech_stopped"})
        assert sb.sent == []
        assert await rt.overlap.transcribed(words) is cancels
        assert [e["type"] for e in sb.sent] == (["output_audio_buffer.clear"] if cancels else [])


async def test_sustained_speech_cancels_without_waiting_for_words(monkeypatch):
    monkeypatch.setattr(backchannel, "SUSTAINED_S", 0.01)
    rt, sb, _ = _runtime()
    rt.overlap.begin()
    await asyncio.sleep(0.05)
    assert [e["type"] for e in sb.sent] == ["output_audio_buffer.clear"]
    assert not rt.overlap.pending


async def test_unrecorded_spend_blocks_new_sessions_until_it_is_written(monkeypatch):
    up = False

    async def write(u):
        return up

    monkeypatch.setattr(ledger, "_write", write)
    monkeypatch.setattr(ledger, "_unwritten", {})
    await ledger.record(ledger.Usage(provider="openai", model="m", purpose="text", response_id="r1"))
    assert not await ledger.flush_unwritten()
    up = True
    assert await ledger.flush_unwritten()


async def test_database_down_is_a_friendly_503(monkeypatch):
    for failure in (OperationalError("select 1", {}, Exception("down")), ConnectionRefusedError()):
        async def down(failure=failure):
            raise failure

        monkeypatch.setattr(session_service, "_gate", lambda *a, down=down: down())
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.post("/api/session", json={"mode": "voice"})
        assert r.status_code == 503 and r.json()["detail"]["code"] == "database_unavailable"
