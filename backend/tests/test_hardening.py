"""Plan items 23-26: readiness, headers, spoof-proof client IPs, safe configuration, retention."""

from __future__ import annotations

import uuid
from datetime import timedelta

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import delete, select
from starlette.requests import Request

from app.core.config import Settings, get_settings
from app.db.base import SessionLocal
from app.db.models import Session as SessionRow
from app.db.models import DemandGap, SessionEvent, Tenant
from app.events.bus import Event
from app.guard.limits import client_ip
from app.main import app
from app.realtime import persistence as store


async def test_liveness_readiness_and_headers() -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        alive, ready = await client.get("/healthz"), await client.get("/readyz")
    assert alive.status_code == 200
    assert ready.json() == {"ok": True, "database": True, "migrated": True, "seeded": True}
    assert "default-src 'none'" in alive.headers["content-security-policy"] and alive.headers["x-request-id"]


def _request(forwarded: str) -> Request:
    return Request({"type": "http", "headers": [(b"x-forwarded-for", forwarded.encode())], "client": ("10.0.0.9", 1)})


def test_a_forged_forwarded_header_is_not_believed(monkeypatch: pytest.MonkeyPatch) -> None:
    assert client_ip(_request("6.6.6.6")) == "10.0.0.9"
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 1)
    assert client_ip(_request("6.6.6.6, 1.2.3.4")) == "1.2.3.4"  # only what our own proxy appended


def test_hosted_deployments_refuse_placeholder_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SESSION_SIGNING_SECRET", "dev-only-secret")
    monkeypatch.setenv("ADMIN_TOKEN", "y" * 24)
    with pytest.raises(ValidationError):
        Settings()
    monkeypatch.setenv("SESSION_SIGNING_SECRET", "x" * 40)
    Settings()


async def test_old_conversation_content_is_purged() -> None:
    sid = uuid.uuid4()
    async with SessionLocal() as db:
        tid = await db.scalar(select(Tenant.id))
        db.add(SessionRow(id=sid, tenant_id=tid, mode="text", prompt_version="t", model="m", status="ended",
                          lease_until=store.now(), ip_hash="t", started_at=store.now() - timedelta(days=4000)))
        await db.commit()
    await store.append_event(Event(session_id=sid, kind="user_utterance", payload={"text": "old"}, key=f"{sid}:old"))
    try:
        assert await store.purge_expired(3650) >= 1
        async with SessionLocal() as db:
            assert await db.scalar(select(SessionEvent.id).where(SessionEvent.session_id == sid)) is None
    finally:
        async with SessionLocal() as db:
            await db.execute(delete(SessionRow).where(SessionRow.id == sid))
            await db.commit()


async def test_old_unmet_requests_lose_the_buyers_words_but_keep_their_count() -> None:
    sid, text = uuid.uuid4(), f"purple hovercraft {uuid.uuid4().hex}"
    async with SessionLocal() as db:
        tid = await db.scalar(select(Tenant.id))
        assert tid is not None
    await store.upsert_demand_gap(tid, sid, text, "no_match", {"colour": ["purple"]})
    async with SessionLocal() as db:
        gap = await db.scalar(select(DemandGap).where(DemandGap.raw_text == text))
        assert gap is not None
        gap_id, gap.first_seen = gap.id, store.now() - timedelta(days=4000)
        await db.commit()
    try:
        await store.purge_expired(3650)
        await store.purge_expired(3650)  # idempotent
        async with SessionLocal() as db:
            old = await db.get(DemandGap, gap_id)
            assert old is not None
            assert (old.raw_text, old.filters, old.session_ids, old.count) == ("", {}, [], 1)
            assert old.normalized_key == f"expired:{gap_id}"
    finally:
        async with SessionLocal() as db:
            await db.execute(delete(DemandGap).where(DemandGap.id == gap_id))
            await db.commit()
