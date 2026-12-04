"""Session lifecycle: prepare (caps, row, token) -> attach_call (SDP -> OpenAI call -> sideband), resume, reaper.

Two-step flow so the browser can use the official @openai/agents-realtime WebRTC transport, which POSTs the raw SDP
to a configurable `baseUrl` (we point it at /api/realtime/calls) and reads the call id from `Location`.
Guardrails live here: passcode, concurrency cap, daily $ cap, circuit breaker (aiobreaker).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from functools import lru_cache
from typing import Any

import structlog
import yaml
from aiobreaker import CircuitBreaker, CircuitBreakerError, CircuitBreakerState
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Session as SessionRow
from app.db.models import Tenant
from app.domain.session import SessionAggregate
from app.protocol.ui import SearchView
from app.realtime import persistence as store
from app.realtime.config import PROMPT_VERSION, session_config
from app.realtime.runtime import SessionRuntime, runtimes
from app.realtime.sideband import Sideband
from app.retrieval.apply import apply_search
from app.usage.ledger import flush_unwritten, spend_today_usd
from app.usage.metered import get_metered

log = structlog.get_logger()
ADMISSION_LOCK = 0x_CA45A1E  # Postgres advisory lock: counting and inserting a session happen as one step
PURGE_EVERY_S = 3600
DROP_SETTLE_S = 2.0  # lets a closing tab say goodbye before a lost call is blamed on the provider
PENDING_TTL_S = 60
RESUME_NOTES_TIMEOUT_S = 5.0


class SessionError(Exception):
    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# ----------------------------------------------------------------------------- tokens / tenant
def _signer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().session_signing_secret.get_secret_value(), salt="ws-token")


def make_token(session_id: uuid.UUID) -> str:
    return _signer().dumps({"sid": str(session_id)})


def session_id_from_token(token: str) -> uuid.UUID | None:
    try:
        max_age = get_settings().session_token_ttl_hours * 3600
        return uuid.UUID(str(_signer().loads(token, max_age=max_age).get("sid")))
    except (BadSignature, ValueError):
        return None


def verify_token(token: str, session_id: uuid.UUID) -> bool:
    sid = session_id_from_token(token)
    return sid is not None and hmac.compare_digest(str(sid), str(session_id))


def hash_ip(ip: str) -> str:
    secret = get_settings().session_signing_secret.get_secret_value()
    return hashlib.sha256(f"{secret}:{ip}".encode()).hexdigest()[:32]


@lru_cache
def tenant_config() -> dict[str, Any]:
    s = get_settings()
    cfg: dict[str, Any] = yaml.safe_load((s.tenants_dir / f"{s.tenant_slug}.yaml").read_text(encoding="utf-8"))
    return cfg


async def tenant_id() -> uuid.UUID:
    async with SessionLocal() as db:
        tid = await db.scalar(select(Tenant.id).where(Tenant.slug == get_settings().tenant_slug))
    if tid is None:
        raise SessionError("not_seeded", "Inventory not seeded", 503)
    return tid


# ----------------------------------------------------------------------------- circuit breaker (ADR-0020)
# aiobreaker: 2 consecutive provider failures open the breaker for 2 minutes; clients fall back to browsing/typing.
breaker = CircuitBreaker(fail_max=2, timeout_duration=timedelta(seconds=120), name="openai-realtime")


def breaker_open() -> bool:
    return breaker.current_state is CircuitBreakerState.OPEN


async def _provider_failed() -> None:
    async def fail() -> None:
        raise ConnectionError("realtime call lost")

    with contextlib.suppress(ConnectionError, CircuitBreakerError):
        await breaker.call_async(fail)


# ----------------------------------------------------------------------------- prepare / attach
@dataclass
class Pending:
    agg: SessionAggregate
    resume_ctx: str
    resumed: bool = False
    continuation: bool = False  # automatic rollover of a long call: carry on without greeting again
    created: float = field(default_factory=time.monotonic)


pending: dict[uuid.UUID, Pending] = {}


async def _gate(passcode: str | None) -> None:
    s = get_settings()
    if s.demo_passcode and not hmac.compare_digest(passcode or "", s.demo_passcode):
        raise SessionError("passcode", "A passcode is required for this demo.", 401)
    if not await flush_unwritten():  # fail closed: spend we cannot record is spend we cannot cap
        raise SessionError("ledger_unavailable", "The assistant is unavailable for a moment. Browsing may still work.",
                           503)
    if await spend_today_usd() >= s.daily_budget_usd:
        raise SessionError("daily_budget", "The demo has reached its daily limit. Browsing still works.", 429)


async def _claim_slot(db: AsyncSession, replacing: uuid.UUID | None) -> None:
    """Holds the lock until the caller commits its session row, so parallel requests cannot both take the last slot."""
    await db.execute(select(func.pg_advisory_xact_lock(ADMISSION_LOCK)))
    active = await db.scalar(select(func.count()).select_from(SessionRow).where(
        SessionRow.status == "active", SessionRow.lease_until > store.now(),
        SessionRow.id != (replacing or uuid.UUID(int=0))))
    if (active or 0) >= get_settings().max_concurrent_sessions:
        raise SessionError("busy", "The assistant is busy right now. Please try again in a minute.", 429)


async def _resume_context(agg: SessionAggregate) -> str:
    """<=600 tokens built by code: profile + current screen + notes + last turns (ADR-0020)."""
    detached = SessionRuntime(agg, get_metered(), "", None)
    await detached.restore()
    with contextlib.suppress(TimeoutError):  # bring the notes up to date; the last turns cover a failure
        await asyncio.wait_for(detached.handoff.refresh_notes(), timeout=RESUME_NOTES_TIMEOUT_S)
    turns = [f"{'Buyer' if t['role'] == 'user' else 'You'}: {t['text'][:160]}"
             for t in await store.recent_utterances(agg.session_id, 6)]
    prof = {k: v for k, v in agg.profile.model_dump().items() if v}
    parts = [f"Buyer profile so far: {json.dumps(prof, ensure_ascii=False)}" if prof else "",
             f"Search filters: {', '.join(c['label'] for c in agg.search.active_chips())}"
             if agg.search.active_chips() else "",
             f"Shortlist: {agg.shortlist}" if agg.shortlist else "",
             f"Earlier summary: {agg.summary}" if agg.summary else "",
             "Last turns:\n" + "\n".join(turns) if turns else ""]
    return "\n".join(p for p in parts if p)


async def _hand_over_search(agg: SessionAggregate, view: SearchView) -> None:
    try:
        async with SessionLocal() as db:
            await apply_search(db, agg, view.as_delta(), get_metered(),
                               semantic_enabled=get_settings().semantic_search_enabled)
    except Exception:  # noqa: BLE001 - the conversation can start without them
        log.exception("session.search_handover_failed", session_id=str(agg.session_id))
        return
    await store.save_aggregate(agg)


async def prepare_session(mode: str, passcode: str | None, ip: str, resume_from: uuid.UUID | None = None,
                          visitor_id: str | None = None, resume_token: str | None = None,
                          search: SearchView | None = None) -> dict[str, Any]:
    """Step 1: caps + session row + signed token. No provider call yet. Resuming keeps the SAME session (ADR-0031)."""
    s = get_settings()
    if resume_from and not (resume_token and verify_token(resume_token, resume_from)
                            and await store.is_resumable(resume_from)):
        raise SessionError("not_resumable", "That conversation has finished. Starting a new one.", 409)
    await _gate(passcode)
    if mode not in ("voice", "text"):
        raise SessionError("bad_mode", "Unknown mode.", 422)
    if mode == "voice" and breaker_open():
        raise SessionError("voice_unavailable", "Voice is temporarily unavailable. You can type to Ava instead.", 503)

    tid, tenant = await tenant_id(), tenant_config()
    model = s.openai_text_fallback_model if mode == "text" else s.openai_realtime_model
    sid = resume_from or uuid.uuid4()
    resume_ctx, continuation = "", False
    if resume_from:
        pending.pop(sid, None)
        if previous := runtimes.get(sid):
            if previous.rotating and mode == "voice":  # make before break: it hangs up once the new call exists
                continuation = previous.greeted  # a call lost before hello still says hello
                await store.save_aggregate(previous.agg)
            else:
                await previous.end("resumed")
        agg = await store.load_aggregate(sid, tenant)
        if agg is None:
            raise SessionError("not_resumable", "That conversation has finished. Starting a new one.", 409)
        resume_ctx = await _resume_context(agg)
        if continuation:
            resume_ctx += ("\nThe conversation is continuing without a break: do not greet, welcome them back "
                           "or introduce yourself again.")
        async with SessionLocal() as db:
            await _claim_slot(db, sid)
            await store.reopen_session(sid, PENDING_TTL_S, mode=mode, model=model, prompt_version=PROMPT_VERSION)
            await db.commit()
    else:
        agg = SessionAggregate(session_id=sid, tenant_id=tid, tenant=tenant)
        async with SessionLocal() as db:
            await _claim_slot(db, None)
            db.add(SessionRow(id=sid, tenant_id=tid, visitor_id=(visitor_id or "")[:64] or None, mode=mode,
                              prompt_version=PROMPT_VERSION, model=model,
                              lease_until=store.now() + timedelta(seconds=PENDING_TTL_S), ip_hash=hash_ip(ip)))
            await db.commit()
        await store.save_aggregate(agg)
    if search is not None:  # the filters the buyer set by hand come with them (ADR-0039)
        await _hand_over_search(agg, search)
    if mode == "text":  # no call to create: the runtime is live immediately (Agents SDK drives the turns)
        rt = SessionRuntime(agg, get_metered(), model, None, "text")
        rt.resumed, rt.resume_context = bool(resume_from), resume_ctx
        runtimes[sid] = rt
        await rt.start(None)
    else:
        pending[sid] = Pending(agg, resume_ctx, bool(resume_from), continuation)
    return {"session_id": str(sid), "ws_token": make_token(sid),
            "model": model, "resumed": bool(resume_from), "ducking": s.backchannel_ducking_enabled}


async def attach_call(token: str, sdp_offer: str) -> tuple[str, str]:
    """Step 2: the browser's raw SDP offer (posted by the OpenAI JS transport) -> call -> sideband -> SDP answer."""
    sid = session_id_from_token(token)
    p = pending.pop(sid, None) if sid else None
    if sid is None or p is None:
        raise SessionError("no_pending_session", "No session is waiting for a call.", 409)
    s, metered = get_settings(), get_metered()
    rt = SessionRuntime(p.agg, metered, s.openai_realtime_model, None, "voice")
    rt.locked = session_config(p.agg.tenant, p.resume_ctx)
    rt.resumed = p.resumed
    rt.remember_numbers(p.resume_ctx)  # facts carried over are legitimate to repeat (spoken-price check)
    if p.continuation:
        rt.skip_greeting()

    async def _create() -> tuple[str, str]:
        assert rt.locked is not None
        return await metered.create_call(sdp_offer, rt.locked)

    began = time.monotonic()
    try:
        call_id, answer = await breaker.call_async(_create)
    except CircuitBreakerError as e:
        await store.end_session_row(sid, "provider_error")
        raise SessionError("voice_unavailable", "Voice is temporarily unavailable.", 503) from e
    except Exception as e:  # noqa: BLE001
        await store.end_session_row(sid, "provider_error")
        log.exception("session.attach_failed", session_id=str(sid))
        raise SessionError("provider_error", "Could not start the voice session.", 502) from e

    rt.call_id = call_id
    log.info("session.call_created", session_id=str(sid), ms=round((time.monotonic() - began) * 1000))
    if old := runtimes.get(sid):  # before the row is marked active again: ending it marks the row ended
        await old.end("resumed")
    if p.resumed and (latest := await store.load_aggregate(sid, p.agg.tenant)):
        rt.agg = latest  # includes whatever happened on the old call while this one was being set up
    async with SessionLocal() as db:
        await db.execute(update(SessionRow).where(SessionRow.id == sid).values(
            call_id=call_id, status="active", ended_at=None, ended_reason=None,
            lease_until=store.now() + timedelta(seconds=60)))
        await db.commit()
    runtimes[sid] = rt
    await rt.start(None)
    rt.spawn(_attach_sideband(rt, call_id), "sideband-attach")  # the browser gets its answer without waiting
    return call_id, answer


async def _attach_sideband(rt: SessionRuntime, call_id: str) -> None:
    began = time.monotonic()
    structlog.contextvars.bind_contextvars(session_id=str(rt.agg.session_id), call_id=call_id)  # and its read loop

    async def dropped(reason: str) -> None:
        await asyncio.sleep(DROP_SETTLE_S)
        if rt.ending or rt.rotating:
            return  # we hung up, or are replacing the call
        if rt.sockets:  # the buyer is still here, so it was not them leaving
            await _provider_failed()
        await rt.on_ai_drop(reason)

    sb = Sideband(get_metered().openai, call_id, rt.on_sideband_event, dropped)
    try:
        await sb.start()
    except Exception as e:  # noqa: BLE001 - without the control channel there are no tools: treat it as a drop
        await sb.close()
        await _provider_failed()
        await rt.on_ai_drop(f"attach failed: {e!r}")
        return
    await rt.attach_sideband(sb)
    log.info("session.attached", session_id=str(rt.agg.session_id), ms=round((time.monotonic() - began) * 1000))


async def snapshot_runtime(session_id: uuid.UUID) -> SessionRuntime | None:
    """Live runtime if present, else a detached one rebuilt from Postgres (refresh after session ended)."""
    if rt := runtimes.get(session_id):
        return rt
    agg = await store.load_aggregate(session_id, tenant_config())
    if agg is None:
        return None
    detached = SessionRuntime(agg, get_metered(), "", None)
    await detached.restore()
    return detached


# ----------------------------------------------------------------------------- reaper (lease expiry)
async def reap_once() -> int:
    """End sessions whose lease expired (browser closed without hanging up) -> frees the concurrency slot."""
    now = time.monotonic()
    for sid in [k for k, v in pending.items() if now - v.created > PENDING_TTL_S]:
        pending.pop(sid, None)
    async with SessionLocal() as db:
        ids = (await db.scalars(select(SessionRow.id).where(
            SessionRow.status == "active", SessionRow.lease_until < store.now()))).all()
    for sid in ids:
        if rt := runtimes.get(sid):
            await rt.end("lease_expired")
        else:  # never attached, or server restarted: mark interrupted so the client can resume
            await store.end_session_row(sid, "interrupted")
    return len(ids)


async def reaper_loop() -> None:
    purged_at = 0.0
    while True:
        await asyncio.sleep(30)
        try:
            if time.monotonic() - purged_at >= PURGE_EVERY_S:
                purged_at = time.monotonic()
                if removed := await store.purge_expired(get_settings().retention_days):
                    log.info("retention.purged", rows=removed)
            n = await reap_once()
            if n:
                log.info("reaper.ended", count=n)
        except Exception:  # noqa: BLE001
            log.exception("reaper.failed")


async def shutdown_all() -> None:
    """Graceful deploy: tell clients, end sessions (they resume via snapshot + resume flow)."""
    for rt in list(runtimes.values()):
        await rt.notify("maintenance", "We're updating the assistant. Reload to resume in a moment.")
        await rt.end("shutdown")
    await get_metered().aclose()
