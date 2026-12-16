"""A callback request must be visible to the retailer: overview, its own table and the transcript. Real Postgres."""

from __future__ import annotations

import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Lead, Tenant
from app.db.models import Session as SessionRow
from app.main import app
from app.realtime import persistence as store

pytestmark = pytest.mark.integration


async def test_a_callback_request_shows_up_in_admin() -> None:
    token = get_settings().admin_token.get_secret_value()
    sid = uuid.uuid4()
    async with SessionLocal() as db:
        tid = await db.scalar(select(Tenant.id))
        if tid is None or not token:
            pytest.skip("needs a seeded DB and ADMIN_TOKEN")
        db.add(SessionRow(id=sid, tenant_id=tid, mode="text", prompt_version="t", model="m", status="ended",
                          lease_until=store.now(), ip_hash="t", started_at=store.now() - timedelta(minutes=1)))
        await db.flush()
        db.add(Lead(session_id=sid, kind="handoff", name="Test Caller", phone="07000 000000",
                    preferred_time="Morning", summary="", consent=True))
        await db.commit()
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8010") as client:
            await client.post("/admin/login", data={"username": "admin", "password": token})
            for path in ("/admin/overview", "/admin/lead/list", f"/admin/transcript/{sid}"):
                page = await client.get(path)
                assert page.status_code == 200, path
                assert "Test Caller" in page.text and "07000 000000" in page.text, path
            assert "callback" in (await client.get("/admin/transcript")).text
    finally:
        async with SessionLocal() as db:
            await db.execute(delete(Lead).where(Lead.session_id == sid))
            await db.execute(delete(SessionRow).where(SessionRow.id == sid))
            await db.commit()
