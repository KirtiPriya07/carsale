"""ADR-0035: the transcript is in conversation order and shows only what was heard."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, select

from app.db.base import SessionLocal
from app.db.models import Session as SessionRow
from app.db.models import SessionEvent, Tenant
from app.events.bus import Event
from app.realtime import persistence as store
from app.realtime import transcript
from tests.test_config_lock import _runtime

REPLY = "The Golf is nineteen thousand pounds and it has a very big boot for the class"


def test_a_talked_over_reply_is_cut_to_what_was_heard() -> None:
    heard = transcript.heard_estimate(REPLY, 2000, audio_ms=4000)
    assert REPLY.startswith(heard) and 0 < len(heard) < len(REPLY) / 2 + 1 and not heard.endswith(" ")
    assert transcript.heard_estimate(REPLY, 9000, audio_ms=4000) == REPLY
    assert transcript.heard_estimate(REPLY, 0) == ""


def test_lines_follow_the_conversation_and_apply_cuts_that_arrive_later() -> None:
    out = transcript.lines([
        ("assistant_utterance", {"text": REPLY, "item_id": "a1", "audio_ms": 4000}, 20),
        ("user_utterance", {"text": "How big is the boot?", "item_id": "u1"}, 10),  # transcribed late
        ("assistant_truncated", {"item_id": "a1", "heard_ms": 2000}, 30),
    ])
    assert [line.role for line in out] == ["user", "assistant"]
    assert out[1].interrupted and f"{out[1].text} {out[1].unheard}" == REPLY


async def test_truncation_corrects_the_live_captions() -> None:
    rt, _, _ = _runtime()
    logged: list[str] = []

    async def log(kind: str, *a: Any, **k: Any) -> None:
        logged.append(kind)

    rt.log = log  # type: ignore[method-assign]
    await rt.on_sideband_event({"type": "conversation.item.truncated", "item_id": "a1", "audio_end_ms": 1000})
    await rt.on_sideband_event({"type": "response.done", "response": {"id": "r1", "status": "cancelled", "output": [
        {"type": "message", "id": "a1", "content": [{"transcript": REPLY}]}]}})
    assert "assistant_truncated" in logged
    caption = rt._captions[-1]  # noqa: SLF001
    assert caption["unheard"] and caption["text"].endswith(transcript.CUT) and len(caption["text"]) < len(REPLY)


async def test_the_log_numbers_events_itself_and_ignores_redelivery() -> None:
    sid = uuid.uuid4()
    async with SessionLocal() as db:
        tid = await db.scalar(select(Tenant.id))
        db.add(SessionRow(id=sid, tenant_id=tid, mode="text", prompt_version="t", model="m",
                          lease_until=store.now(), ip_hash="t"))
        await db.commit()
    try:
        first = Event(session_id=sid, kind="user_utterance", payload={"text": "one"}, key=f"{sid}:1", position=2)
        for e in (first, first, Event(session_id=sid, kind="user_utterance", payload={"text": "zero"},
                                      key=f"{sid}:2", position=1)):
            await store.append_event(e)
        async with SessionLocal() as db:
            seqs = (await db.scalars(select(SessionEvent.seq).where(SessionEvent.session_id == sid))).all()
        assert sorted(seqs) == [1, 2]
        assert [c["text"] for c in await store.recent_utterances(sid, 5)] == ["zero", "one"]
    finally:
        async with SessionLocal() as db:
            await db.execute(delete(SessionEvent).where(SessionEvent.session_id == sid))
            await db.execute(delete(SessionRow).where(SessionRow.id == sid))
            await db.commit()
