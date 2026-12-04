"""Admin dashboard on `sqladmin` (library-first, ADR-0028): table views for every entity + two custom pages
(Overview with token/cost/latency/security KPIs; Transcript with the structured conversation, tool cards and RAG).

Security: ADMIN_TOKEN checked with hmac.compare_digest; signed HttpOnly SameSite=Strict session cookie; login
throttling per IP; deny-by-default when no token is configured; X-Robots-Tag noindex.
"""

from __future__ import annotations

import hmac
import json
import statistics
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

import structlog
from fastapi import FastAPI, Request
from markupsafe import Markup
from sqladmin import Admin, BaseView, ModelView, expose
from sqladmin.authentication import AuthenticationBackend
from sqlalchemy import func, select, text
from starlette.responses import JSONResponse, RedirectResponse, Response

from app.admin.timeline import build_timeline, summarise
from app.core.config import get_settings
from app.db.base import SessionLocal, engine
from app.db.models import (
    BuyerProfile,
    DemandGap,
    Lead,
    SecurityEvent,
    SessionEvent,
    UsageEvent,
    Vehicle,
)
from app.db.models import Session as SessionRow
from app.guard.limits import client_ip

log = structlog.get_logger()
TEMPLATES = Path(__file__).parent / "templates"
LOGIN_WINDOW_S, LOGIN_MAX_FAILS = 300, 5
_fails: dict[str, list[float]] = defaultdict(list)


# ----------------------------------------------------------------------------- auth
class TokenAuth(AuthenticationBackend):
    async def login(self, request: Request) -> bool:
        ip = client_ip(request)
        now = time.monotonic()
        _fails[ip] = [t for t in _fails[ip] if now - t < LOGIN_WINDOW_S]
        if len(_fails[ip]) >= LOGIN_MAX_FAILS:
            log.warning("admin.login_throttled", ip_hash=hash(ip) % 10_000)
            return False
        form = await request.form()
        given = str(form.get("password", ""))
        expected = get_settings().admin_token.get_secret_value()
        if expected and hmac.compare_digest(given.encode(), expected.encode()):  # deny by default if unset
            request.session.update({"admin": True, "at": int(time.time())})
            return True
        _fails[ip].append(now)
        return False

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        return bool(request.session.get("admin"))


# ----------------------------------------------------------------------------- table views
class _ReadOnly(ModelView):
    can_create = False
    can_edit = False
    can_delete = False
    page_size = 50
    page_size_options = [25, 50, 100]


def _short(v: Any) -> str:
    return str(v)[:8] if v else ""


def _transcript_link(sid: uuid.UUID | None) -> Markup | str:
    if not sid:
        return ""
    return Markup('<a href="/admin/transcript/{}">{} · transcript</a>').format(sid, _short(sid))


class SessionAdmin(_ReadOnly, model=SessionRow):
    name, name_plural, icon = "Session", "Sessions", "fa-solid fa-comments"
    column_list = [SessionRow.started_at, SessionRow.id, SessionRow.buyer_name, SessionRow.status,
                   SessionRow.ended_reason, SessionRow.mode, SessionRow.model,
                   SessionRow.prompt_version, SessionRow.token_totals,
                   SessionRow.cost_usd, SessionRow.strikes]
    column_default_sort = [(SessionRow.started_at, True)]
    column_searchable_list = [SessionRow.ended_reason, SessionRow.status]
    column_sortable_list = [SessionRow.started_at, SessionRow.cost_usd, SessionRow.strikes]
    column_formatters = {SessionRow.id: lambda m, a: _transcript_link(m.id),
                         SessionRow.buyer_name: lambda m, a: m.buyer_name or "—"}
    column_formatters_detail = {SessionRow.id: lambda m, a: _transcript_link(m.id)}
    column_details_exclude_list = [SessionRow.ip_hash]


def _car(v: Vehicle | None) -> str:
    return f"{v.year} {v.make} {v.model} ({v.short_id})" if v else "—"


class LeadAdmin(_ReadOnly, model=Lead):
    """Buyers who asked to be called. Contact details live here and on the transcript page only, never in logs."""

    name, name_plural, icon = "Callback request", "Callback requests", "fa-solid fa-phone"
    column_list = [Lead.created_at, Lead.kind, Lead.name, Lead.phone, Lead.preferred_time, Lead.vehicle,
                   Lead.session_id, Lead.summary]
    column_default_sort = [(Lead.created_at, True)]
    column_searchable_list = [Lead.name, Lead.kind]
    column_formatters = {Lead.session_id: lambda m, a: _transcript_link(m.session_id),
                         Lead.vehicle: lambda m, a: _car(m.vehicle)}
    column_formatters_detail = column_formatters


class UsageAdmin(_ReadOnly, model=UsageEvent):
    name, name_plural, icon = "Usage event", "Usage ledger", "fa-solid fa-coins"
    column_list = [UsageEvent.created_at, UsageEvent.provider, UsageEvent.model, UsageEvent.purpose,
                   UsageEvent.input_text, UsageEvent.input_audio, UsageEvent.input_cached, UsageEvent.output_text,
                   UsageEvent.output_audio, UsageEvent.cost_usd, UsageEvent.session_id]
    column_default_sort = [(UsageEvent.created_at, True)]
    column_searchable_list = [UsageEvent.model, UsageEvent.purpose, UsageEvent.provider]
    column_formatters = {UsageEvent.session_id: lambda m, a: _transcript_link(m.session_id)}


class DemandGapAdmin(ModelView, model=DemandGap):
    """Unique / unmet queries. Admin can mark them reviewed or actioned."""

    name, name_plural, icon = "Demand gap", "Demand insights", "fa-solid fa-magnifying-glass-chart"
    can_create = False
    can_delete = False
    column_list = [DemandGap.status, DemandGap.count, DemandGap.kind, DemandGap.raw_text, DemandGap.last_seen,
                   DemandGap.first_seen]
    column_default_sort = [(DemandGap.count, True)]
    column_searchable_list = [DemandGap.raw_text, DemandGap.kind]
    column_sortable_list = [DemandGap.count, DemandGap.last_seen, DemandGap.first_seen]
    column_formatters = {DemandGap.status: lambda m, a: "🆕 NEW" if m.status == "new" else m.status}
    form_columns = [DemandGap.status]
    page_size = 50


class SecurityAdmin(_ReadOnly, model=SecurityEvent):
    name, name_plural, icon = "Security event", "Security events", "fa-solid fa-shield-halved"
    column_list = [SecurityEvent.created_at, SecurityEvent.kind, SecurityEvent.action, SecurityEvent.strike,
                   SecurityEvent.excerpt, SecurityEvent.session_id]
    column_default_sort = [(SecurityEvent.created_at, True)]
    column_searchable_list = [SecurityEvent.kind, SecurityEvent.action, SecurityEvent.excerpt]
    column_formatters = {SecurityEvent.session_id: lambda m, a: _transcript_link(m.session_id)}


class ProfileAdmin(_ReadOnly, model=BuyerProfile):
    name, name_plural, icon = "Buyer profile", "Buyer profiles", "fa-solid fa-user"
    column_list = [BuyerProfile.updated_at, BuyerProfile.session_id, BuyerProfile.name, BuyerProfile.budget_total_max,
                   BuyerProfile.budget_monthly_max, BuyerProfile.colours_preferred, BuyerProfile.colours_avoid,
                   BuyerProfile.body_types, BuyerProfile.fuel, BuyerProfile.transmission, BuyerProfile.must_haves]
    column_default_sort = [(BuyerProfile.updated_at, True)]
    column_searchable_list = [BuyerProfile.name]
    column_formatters = {BuyerProfile.session_id: lambda m, a: _transcript_link(m.session_id)}


class EventAdmin(_ReadOnly, model=SessionEvent):
    name, name_plural, icon = "Event", "Raw event log", "fa-solid fa-list"
    column_list = [SessionEvent.id, SessionEvent.created_at, SessionEvent.kind, SessionEvent.session_id,
                   SessionEvent.payload]
    column_default_sort = [(SessionEvent.id, True)]
    column_searchable_list = [SessionEvent.kind]
    column_formatters = {SessionEvent.session_id: lambda m, a: _transcript_link(m.session_id)}


class VehicleAdmin(_ReadOnly, model=Vehicle):
    name, name_plural, icon = "Vehicle", "Inventory", "fa-solid fa-car"
    column_list = [Vehicle.short_id, Vehicle.make, Vehicle.model, Vehicle.variant, Vehicle.year, Vehicle.category,
                   Vehicle.fuel, Vehicle.price_gbp, Vehicle.mileage, Vehicle.status]
    column_searchable_list = [Vehicle.make, Vehicle.model, Vehicle.short_id]
    column_sortable_list = [Vehicle.short_id, Vehicle.price_gbp, Vehicle.mileage, Vehicle.year]
    column_details_exclude_list = [Vehicle.embedding, Vehicle.search_text]


# ----------------------------------------------------------------------------- custom pages
_SCALARS = {
    "spend_today": "select coalesce(sum(cost_usd),0) from usage_events where created_at >= date('now')",
    "sessions_today": "select count(*) from sessions where started_at >= date('now')",
    "active_now": "select count(*) from sessions where status='active' and lease_until > datetime('now')",
    "demand_new": "select count(*) from demand_gaps where status='new'",
    "leads_24h": "select count(*) from leads where created_at > datetime('now', '-24 hours')",
    "security_24h": "select count(*) from security_events where created_at > datetime('now', '-24 hours')",
}
_TOOL_LATENCY = """
select cast(payload->>'latency_ms' as real) from session_events
where kind = 'tool_call' and payload->>'latency_ms' is not null"""
_VOICE_LATENCY = """
select payload->>'metric', cast(payload->>'ms' as real) from session_events
where kind = 'latency' and created_at > datetime('now', '-7 days') order by 1"""
_BY_PURPOSE = """
select provider, model, purpose, count(*) calls,
       sum(input_text + input_audio + output_text + output_audio) tokens, round(sum(cost_usd), 4) cost
from usage_events group by 1, 2, 3 order by cost desc"""
_BY_DAY = """
select strftime('%m-%d', created_at) as label, round(sum(cost_usd), 4) cost,
       sum(input_text + input_audio + output_text + output_audio) tokens
from usage_events where created_at > datetime('now', '-7 days') group by 1 order by 1"""
_SECURITY = "select kind, action, count(*) n from security_events group by 1, 2 order by n desc limit 8"
_CALLBACKS = """
select l.session_id, strftime('%m-%d %H:%M', l.created_at) requested, l.kind, l.name, l.phone, l.preferred_time,
       trim(coalesce(v.year, '') || ' ' || coalesce(v.make, '') || ' ' || coalesce(v.model, '')) car
from leads l left join vehicles v on v.id = l.vehicle_id order by l.created_at desc limit 8"""
_RECENT = """
select sessions.id, p.name buyer, strftime('%m-%d %H:%M', started_at) started, status, ended_reason, mode, strikes,
       coalesce(cast(token_totals->>'total' as integer), 0) tokens, cost_usd
from sessions left join buyer_profiles p on p.session_id = sessions.id order by started_at desc limit 12"""


def _p50_p95(values: list[float]) -> tuple[float | None, float | None]:
    """SQLite has no percentile function; interpolates between samples like percentile_cont."""
    if len(values) < 2:
        return (values[0], values[0]) if values else (None, None)
    cuts = statistics.quantiles(values, n=100, method="inclusive")
    return cuts[49], cuts[94]


async def overview_data() -> dict[str, Any]:
    s = get_settings()
    data: dict[str, Any] = {"daily_cap": s.daily_budget_usd, "concurrency_cap": s.max_concurrent_sessions,
                            "session_budget": s.session_token_budget}
    async with SessionLocal() as db:
        for key, sql in _SCALARS.items():
            data[key] = (await db.scalar(text(sql))) or 0
        data["spend_today"] = float(data["spend_today"])
        tool_ms = list((await db.scalars(text(_TOOL_LATENCY))).all())
        data["tool_p50"], data["tool_p95"] = _p50_p95(tool_ms)
        data["tool_n"] = len(tool_ms)
        waits: dict[str, list[float]] = defaultdict(list)
        for metric, ms in await db.execute(text(_VOICE_LATENCY)):
            if ms is not None:
                waits[str(metric)].append(ms)
        data["voice_latency"] = [{"metric": k, "n": len(v), "p50": _p50_p95(v)[0], "p95": _p50_p95(v)[1]}
                                 for k, v in waits.items()]
        for key, sql in (("by_purpose", _BY_PURPOSE), ("by_day", _BY_DAY), ("security_kinds", _SECURITY),
                         ("recent", _RECENT), ("callbacks", _CALLBACKS)):
            data[key] = [dict(r._mapping) for r in await db.execute(text(sql))]  # noqa: SLF001
    data["by_day"] = [{"label": r["label"], "cost": float(r["cost"] or 0), "tokens": int(r["tokens"] or 0)}
                      for r in data["by_day"]]
    return data


class OverviewView(BaseView):
    name, icon = "Overview", "fa-solid fa-gauge-high"

    @expose("/overview", methods=["GET"], identity="overview")
    async def overview(self, request: Request) -> Response:
        return await self.templates.TemplateResponse(request, "overview.html", {"d": await overview_data()})


class TranscriptView(BaseView):
    name, icon = "Transcript", "fa-solid fa-file-lines"

    @expose("/transcript", methods=["GET"], identity="transcript")
    async def index(self, request: Request) -> Response:
        sid = request.query_params.get("id", "").strip()
        if sid:
            return RedirectResponse(f"/admin/transcript/{sid}")
        async with SessionLocal() as db:
            q = select(SessionRow).order_by(SessionRow.started_at.desc()).limit(40)
            rows = (await db.execute(q)).scalars().all()
            asked = set(await db.scalars(select(Lead.session_id).where(Lead.session_id.in_([r.id for r in rows]))))
        return await self.templates.TemplateResponse(request, "transcript_index.html",
                                                     {"sessions": rows, "asked": asked})

    @expose("/transcript/{sid}", methods=["GET"], identity="transcript-detail")
    async def detail(self, request: Request) -> Response:
        try:
            sid = uuid.UUID(request.path_params["sid"])
        except ValueError:
            return Response("bad session id", status_code=400)
        async with SessionLocal() as db:
            row = await db.get(SessionRow, sid)
            if row is None:
                return Response("unknown session", status_code=404)
            prof = await db.get(BuyerProfile, sid)
            events = [(k, p, ts) for k, p, ts in (await db.execute(
                select(SessionEvent.kind, SessionEvent.payload, SessionEvent.created_at)
                .where(SessionEvent.session_id == sid).order_by(SessionEvent.position, SessionEvent.id))).all()]
            leads = (await db.scalars(select(Lead).where(Lead.session_id == sid).order_by(Lead.created_at))).all()
            usage = (await db.execute(
                select(UsageEvent.purpose, func.count(), func.sum(UsageEvent.cost_usd))
                .where(UsageEvent.session_id == sid).group_by(UsageEvent.purpose))).all()
        items = build_timeline(events)
        if request.query_params.get("format") == "json":  # export, also usable as an eval fixture
            return JSONResponse({"session_id": str(sid), "events": [
                {"kind": k, "payload": p, "ts": ts.isoformat() if ts else None} for k, p, ts in events]})
        s = get_settings()
        lf = None
        if s.langfuse_enabled and s.langfuse_project_id:
            lf = f"{s.langfuse_host}/project/{s.langfuse_project_id}/sessions/{sid}"
        return await self.templates.TemplateResponse(request, "transcript.html", {
            "s": row, "profile": prof, "leads": leads, "items": items, "summary": summarise(items), "usage": usage,
            "langfuse_url": lf})


def setup_admin(app: FastAPI) -> Admin:
    s = get_settings()
    auth = TokenAuth(secret_key=s.session_signing_secret.get_secret_value(), session_cookie="ava_admin",
                     same_site="strict", https_only=s.app_env != "local", max_age=8 * 3600)
    admin = Admin(app, engine, authentication_backend=auth, title="Ava · Admin", base_url="/admin",
                  templates_dir=str(TEMPLATES))
    # tojson escapes £ as £; the admin shows readable JSON instead
    admin.templates.env.filters["pretty"] = lambda o: json.dumps(o, indent=2, ensure_ascii=False, default=str)
    for v in (OverviewView, TranscriptView, LeadAdmin, SessionAdmin, UsageAdmin, DemandGapAdmin, SecurityAdmin,
              ProfileAdmin, EventAdmin, VehicleAdmin):
        # ModelView is itself a BaseView subclass, so test for it first (otherwise tables get no session_maker)
        (admin.add_view if issubclass(v, ModelView) else admin.add_base_view)(v)

    @app.middleware("http")
    async def noindex(request: Request, call_next: Any) -> Response:
        resp: Response = await call_next(request)
        if request.url.path.startswith("/admin"):
            resp.headers["X-Robots-Tag"] = "noindex, nofollow"
            resp.headers["Cache-Control"] = "no-store"
        return resp

    return admin
