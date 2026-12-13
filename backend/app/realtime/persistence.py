"""Durable session aggregate + event log (ADR-0019, ADR-0024). The database is the truth."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import String, cast, delete, func, literal, select, update
from sqlalchemy.dialects.sqlite import insert

from app.db.base import SessionLocal
from app.db.models import BuyerProfile, DemandGap, Lead, SecurityEvent, SessionEvent, SessionState
from app.db.models import Session as SessionRow
from app.domain.search import SearchState
from app.domain.session import BuyerProfileData, SessionAggregate
from app.events.bus import Event, bus
from app.protocol.ui import ScreenState
from app.realtime import transcript

# A conversation is ONE session row from hello to goodbye (ADR-0031). Only these reasons finish it for good; anything
# else (refresh, network loss, idle, restart, provider error) leaves it open to resume.
FINAL_REASONS = ("user", "policy", "tampering", "budget")


def now() -> datetime:
    return datetime.now(UTC)


async def append_event(e: Event) -> None:
    """Idempotent by key: a re-delivered event is a no-op. The sequence number is assigned inside the insert, and
    SQLite runs one writer at a time, so a resumed connection can never reuse one an older connection is writing."""
    async with SessionLocal() as db:
        seq = select(func.coalesce(func.max(SessionEvent.seq), 0) + 1).where(
            SessionEvent.session_id == e.session_id).scalar_subquery()
        await db.execute(
            insert(SessionEvent)
            .values(session_id=e.session_id, seq=seq, kind=e.kind, payload=e.payload, idempotency_key=e.key,
                    position=e.position, item_id=e.item_id, previous_item_id=e.previous_item_id)
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
        await db.commit()


bus.subscribe(append_event, durable=True)


async def save_aggregate(agg: SessionAggregate) -> None:
    async with SessionLocal() as db:
        state = dict(session_id=agg.session_id, search_state=agg.search.model_dump(mode="json"),
                     screen_state=agg.screen.model_dump(mode="json"), shortlist=agg.shortlist,
                     summary=agg.summary, last_seq=agg.seq)
        await db.execute(insert(SessionState).values(**state).on_conflict_do_update(
            index_elements=["session_id"], set_={k: v for k, v in state.items() if k != "session_id"}))
        prof = agg.profile.model_dump()
        await db.execute(insert(BuyerProfile).values(session_id=agg.session_id, **prof).on_conflict_do_update(
            index_elements=["session_id"], set_=prof))
        await db.commit()


async def load_aggregate(session_id: uuid.UUID, tenant: dict[str, Any]) -> SessionAggregate | None:
    async with SessionLocal() as db:
        row = await db.get(SessionRow, session_id)
        if row is None:
            return None
        st = await db.get(SessionState, session_id)
        bp = await db.get(BuyerProfile, session_id)
    agg = SessionAggregate(session_id=session_id, tenant_id=row.tenant_id, tenant=tenant)
    if st:
        agg.search = SearchState.model_validate(st.search_state) if st.search_state else SearchState()
        agg.screen = ScreenState.model_validate(st.screen_state) if st.screen_state else ScreenState()
        agg.shortlist, agg.summary, agg.seq = list(st.shortlist), st.summary, st.last_seq
        agg.last_result_ids = list(agg.screen.grid_ids)
    if bp:
        agg.profile = BuyerProfileData.model_validate(
            {k: getattr(bp, k) for k in BuyerProfileData.model_fields})
    return agg


async def max_event_seq(session_id: uuid.UUID) -> int:
    async with SessionLocal() as db:
        return int(await db.scalar(select(func.coalesce(func.max(SessionEvent.seq), 0))
                                   .where(SessionEvent.session_id == session_id)) or 0)


async def count_events(session_id: uuid.UUID, kind: str) -> int:
    async with SessionLocal() as db:
        return int(await db.scalar(select(func.count()).select_from(SessionEvent).where(
            SessionEvent.session_id == session_id, SessionEvent.kind == kind)) or 0)


async def touch_lease(session_id: uuid.UUID, seconds: int) -> None:
    async with SessionLocal() as db:
        await db.execute(update(SessionRow).where(SessionRow.id == session_id, SessionRow.status == "active")
                         .values(lease_until=now() + timedelta(seconds=seconds)))
        await db.commit()


async def add_tokens(session_id: uuid.UUID, tokens: int, cost: float) -> dict[str, int]:
    """Increment session totals atomically; return the new totals (budget watchdog input)."""
    total = func.coalesce(func.json_extract(SessionRow.token_totals, "$.total"), 0) + tokens
    async with SessionLocal() as db:
        row = (await db.execute(
            update(SessionRow).where(SessionRow.id == session_id)
            .values(token_totals=func.json_set(func.coalesce(SessionRow.token_totals, "{}"), "$.total", total),
                    cost_usd=func.coalesce(SessionRow.cost_usd, 0) + cost)
            .returning(SessionRow.token_totals, SessionRow.cost_usd))).first()
        await db.commit()
    if row is None:
        return {}
    return {**row[0], "cost_micro_usd": round(float(row[1]) * 1_000_000)}


async def end_session_row(session_id: uuid.UUID, reason: str) -> None:
    async with SessionLocal() as db:
        await db.execute(update(SessionRow).where(SessionRow.id == session_id, SessionRow.status != "ended")
                         .values(status="ended", ended_at=now(), ended_reason=reason))
        await db.commit()


async def is_resumable(session_id: uuid.UUID) -> bool:
    async with SessionLocal() as db:
        row = await db.get(SessionRow, session_id)
    return row is not None and row.ended_reason not in FINAL_REASONS


async def reopen_session(session_id: uuid.UUID, lease_seconds: int, **values: Any) -> None:
    """The same conversation continues on a new connection: totals, strikes and the event log carry on."""
    async with SessionLocal() as db:
        await db.execute(update(SessionRow).where(SessionRow.id == session_id).values(
            status="active", ended_at=None, ended_reason=None,
            lease_until=now() + timedelta(seconds=lease_seconds), **values))
        await db.commit()


async def finish_session(session_id: uuid.UUID) -> None:
    """The buyer ended the conversation, possibly after it had already been interrupted."""
    async with SessionLocal() as db:
        await db.execute(update(SessionRow).where(
            SessionRow.id == session_id, func.coalesce(SessionRow.ended_reason, "").not_in(FINAL_REASONS),
        ).values(status="ended", ended_at=now(), ended_reason="user"))
        await db.commit()


async def recent_utterances(session_id: uuid.UUID, limit: int) -> list[dict[str, str]]:
    """The last `limit` lines in conversation order, with talked-over replies cut to what was heard."""
    async with SessionLocal() as db:
        rows = (await db.execute(select(SessionEvent.kind, SessionEvent.payload, SessionEvent.position).where(
            SessionEvent.session_id == session_id,
            SessionEvent.kind.in_(["user_utterance", "assistant_utterance", "assistant_truncated"]),
        ).order_by(SessionEvent.position.desc()).limit(limit * 2))).all()
    return [line.as_caption() for line in transcript.lines((r[0], r[1], r[2]) for r in reversed(rows))][-limit:]


async def purge_expired(days: int) -> int:
    """Retention: conversation content and lead contact details go; the cost ledger and counts stay."""
    if days <= 0:
        return 0
    cutoff = now() - timedelta(days=days)
    async with SessionLocal() as db:
        old = select(SessionRow.id).where(SessionRow.started_at < cutoff, SessionRow.status != "active")
        removed = 0
        for model in (SessionEvent, SessionState, BuyerProfile, SecurityEvent):
            result = await db.execute(delete(model).where(model.session_id.in_(old)))
            removed += int(getattr(result, "rowcount", 0) or 0)
        await db.execute(update(Lead).where(Lead.created_at < cutoff).values(phone=None, name=None, summary=""))
        # Unmet requests keep their count; the buyer's words (also in the key) and session links go. The words are
        # from the first sighting, so age is first_seen; asking again afterwards starts a new row.
        expired_key = literal("expired:") + cast(DemandGap.id, String)
        await db.execute(update(DemandGap).where(
            DemandGap.first_seen < cutoff, DemandGap.normalized_key.not_like("expired:%"),
        ).values(raw_text="", filters={}, session_ids=[], normalized_key=expired_key))
        await db.commit()
    return removed


def normalize_key(text: str, kind: str) -> str:
    t = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    return f"{kind}:{' '.join(t.split())[:240]}"


async def upsert_demand_gap(tenant_id: uuid.UUID, session_id: uuid.UUID, raw_text: str, kind: str,
                            filters: dict[str, Any]) -> None:
    """Exact-key dedupe (embedding dedupe is a Could). New key => status 'new' (badged NEW in admin)."""
    key = normalize_key(raw_text or str(sorted(filters.items())), kind)
    async with SessionLocal() as db:
        stmt = insert(DemandGap).values(tenant_id=tenant_id, normalized_key=key, raw_text=raw_text[:500],
                                        kind=kind, filters=filters, session_ids=[str(session_id)])
        await db.execute(stmt.on_conflict_do_update(
            index_elements=["tenant_id", "normalized_key"],
            set_={"count": DemandGap.count + 1, "last_seen": now(),
                  "session_ids": func.json_insert(DemandGap.session_ids, "$[#]", str(session_id))}))
        await db.commit()


async def add_strike(session_id: uuid.UUID) -> int:
    """Atomically increment the session's strike counter; returns the new count."""
    async with SessionLocal() as db:
        strikes = await db.scalar(update(SessionRow).where(SessionRow.id == session_id)
                                  .values(strikes=func.coalesce(SessionRow.strikes, 0) + 1)
                                  .returning(SessionRow.strikes))
        await db.commit()
    return int(strikes or 0)


async def add_security_event(session_id: uuid.UUID, kind: str, excerpt: str, action: str, strike: int) -> None:
    async with SessionLocal() as db:
        db.add(SecurityEvent(session_id=session_id, kind=kind, excerpt=excerpt[:300], action=action, strike=strike))
        await db.commit()
