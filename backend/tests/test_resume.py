"""One conversation is one session from hello to goodbye (ADR-0031). Real Postgres, no provider calls (text mode)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, select

from app.db.base import SessionLocal
from app.db.models import BuyerProfile, SessionEvent, SessionState, Tenant
from app.db.models import Session as SessionRow
from app.protocol.ui import UIEvent
from app.realtime import persistence as store
from app.realtime.handoff import Handoff
from app.realtime.runtime import runtimes
from app.realtime.session_service import SessionError, prepare_session

pytestmark = pytest.mark.integration


@pytest.fixture
async def created(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[uuid.UUID]]:
    async with SessionLocal() as db:
        if await db.scalar(select(Tenant.id).where(Tenant.slug == "northgate")) is None:
            pytest.skip("DB not seeded (run scripts/seed.py)")

    async def no_summary(self: Handoff) -> bool:
        return False

    monkeypatch.setattr(Handoff, "refresh_notes", no_summary)
    ids: list[uuid.UUID] = []
    yield ids
    for sid in ids:  # leave no test conversations in the developer's dashboard
        if rt := runtimes.get(sid):
            await rt.end("user")
        async with SessionLocal() as db:
            for model in (SessionEvent, SessionState, BuyerProfile):
                await db.execute(delete(model).where(model.session_id == sid))
            await db.execute(delete(SessionRow).where(SessionRow.id == sid))
            await db.commit()


async def _start(created: list[uuid.UUID]) -> tuple[uuid.UUID, str]:
    out = await prepare_session("text", None, "127.0.0.1")
    sid = uuid.UUID(out["session_id"])
    created.append(sid)
    return sid, out["ws_token"]


async def _resume(sid: uuid.UUID, token: str) -> dict[str, object]:
    return await prepare_session("text", None, "127.0.0.1", resume_from=sid, resume_token=token)


async def _say(sid: uuid.UUID, text: str, cseq: int) -> None:
    rt = runtimes[sid]
    await rt.log("user_utterance", {"text": text, "mode": "text"})
    await rt.on_user_event(UIEvent(cseq=cseq, type="shortlist_toggle", payload={"id": "V001"}))


@pytest.mark.parametrize("interruption", ["idle", "lease_expired", "shutdown", "resumed"])
async def test_an_interrupted_conversation_resumes_into_the_same_transcript(
    created: list[uuid.UUID], interruption: str
) -> None:
    sid, token = await _start(created)
    await _say(sid, "hello", 1)
    await runtimes[sid].end(interruption)

    out = await _resume(sid, token)
    assert out["session_id"] == str(sid) and out["resumed"]
    history = (await runtimes[sid].build_snapshot()).payload.captions  # type: ignore[union-attr]
    assert [c["text"] for c in history] == ["hello"]  # the transcript comes back on screen
    await _say(sid, "I'm back", 1)  # the browser restarts its numbering on every connection

    async with SessionLocal() as db:
        row = await db.get(SessionRow, sid)
        events = (await db.execute(select(SessionEvent.kind, SessionEvent.payload)
                                   .where(SessionEvent.session_id == sid).order_by(SessionEvent.id))).all()
    assert row is not None and row.status == "active" and row.ended_reason is None
    assert [p["text"] for k, p in events if k == "user_utterance"] == ["hello", "I'm back"]
    kinds = [k for k, _ in events]
    assert kinds.count("session_started") == 1 and kinds.count("session_resumed") == 1
    assert kinds.count("user_ui_event") == 2


async def test_resuming_a_live_conversation_takes_it_over(created: list[uuid.UUID]) -> None:
    sid, token = await _start(created)
    first = runtimes[sid]
    await _resume(sid, token)
    assert first.ending and runtimes[sid] is not first and not runtimes[sid].ending


@pytest.mark.parametrize("reason", ["user", "policy", "budget", "tampering"])
async def test_a_finished_conversation_cannot_be_resumed(created: list[uuid.UUID], reason: str) -> None:
    sid, token = await _start(created)
    await runtimes[sid].end(reason)
    with pytest.raises(SessionError) as err:
        await _resume(sid, token)
    assert err.value.code == "not_resumable"


async def test_ending_an_interrupted_conversation_finishes_it(created: list[uuid.UUID]) -> None:
    sid, _ = await _start(created)
    await runtimes[sid].end("lease_expired")
    await store.finish_session(sid)
    assert not await store.is_resumable(sid)


async def test_resume_needs_the_conversation_token(created: list[uuid.UUID]) -> None:
    sid, _ = await _start(created)
    other, other_token = await _start(created)
    with pytest.raises(SessionError):
        await _resume(sid, other_token)
    assert not runtimes[sid].ending and other != sid
