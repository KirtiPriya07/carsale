"""Session REST + UI WebSocket endpoints."""

from __future__ import annotations

import hmac
import uuid
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from starlette.websockets import WebSocketState

from app.core.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Lead
from app.guard.limits import client_ip, limiter
from app.protocol.ui import SearchView
from app.realtime import persistence as store
from app.realtime import text_agent
from app.realtime.runtime import runtimes
from app.realtime.session_service import (
    SessionError,
    attach_call,
    pending,
    prepare_session,
    snapshot_runtime,
    tenant_id,
    verify_token,
)
from app.repo.vehicles import get_by_short_ids
from app.usage.metered import get_metered

log = structlog.get_logger()
router = APIRouter()
UI_SUBPROTOCOL = "ui.v1"


class CreateSessionBody(BaseModel):
    mode: str = "voice"
    passcode: str | None = Field(None, max_length=100)
    resume_from: uuid.UUID | None = None
    resume_token: str | None = Field(None, max_length=300)  # proves the caller owns that conversation
    visitor_id: str | None = Field(None, max_length=64)
    search: SearchView | None = None  # the filter controls as the buyer left them


class LeadBody(BaseModel):
    kind: Literal["reserve", "callback", "handoff"] = "callback"
    vehicle_id: str | None = Field(None, pattern=r"^V\d{3}$")
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(pattern=r"^[+0-9 ()-]{7,20}$")
    preferred_time: str | None = Field(None, max_length=60)
    consent: bool


class SessionCreated(BaseModel):
    session_id: str
    ws_token: str
    model: str
    resumed: bool
    ducking: bool = False  # lower the volume while the buyer talks over a reply


class TextOut(BaseModel):
    accepted: bool
    reply: str | None = None  # text mode returns the assistant's reply; voice mode streams it over WebRTC
    trace: dict[str, Any] | None = None  # evals only: tool calls + guard verdict (needs the X-Eval-Key header)


class Ok(BaseModel):
    ok: bool = True


class TextBody(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    message_id: str | None = Field(None, pattern=r"^[A-Za-z0-9-]{8,40}$")  # idempotency key for retries


def _auth(session_id: uuid.UUID, token: str | None) -> None:
    if not token or not verify_token(token, session_id):
        raise HTTPException(401, "invalid session token")
    structlog.contextvars.bind_contextvars(session_id=str(session_id))


@router.post("/api/warm", response_model=Ok, tags=["session"])
@limiter.limit("12/minute")
async def post_warm(request: Request) -> Ok:
    """The buyer is hovering over "Talk to Ava". No session, no slot, no cost."""
    await tenant_id()  # a pooled database connection
    await get_metered().warm_up()
    return Ok()


@router.post("/api/session", response_model=SessionCreated, tags=["session"])
@limiter.limit("10/minute")
async def post_session(request: Request, body: CreateSessionBody) -> dict[str, Any]:
    """Step 1: caps + session + signed token. The voice call itself is created by /api/realtime/calls."""
    try:
        return await prepare_session(body.mode, body.passcode, client_ip(request), body.resume_from,
                                     body.visitor_id, body.resume_token, body.search)
    except SessionError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.message}) from e


@router.post("/api/realtime/calls", include_in_schema=False)
@limiter.limit("10/minute")
async def post_realtime_call(request: Request, authorization: Annotated[str | None, Header()] = None) -> Response:
    """Step 2: same wire contract as OpenAI's POST /v1/realtime/calls (raw SDP in, raw SDP out, call id in the
    Location header) so the official @openai/agents-realtime WebRTC transport can use us as its `baseUrl`.
    The OpenAI key and the session config stay on the server (ADR-0002)."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    sdp = (await request.body()).decode("utf-8", "replace")
    if not token or not sdp.startswith("v=0") or len(sdp) > 20_000:
        raise HTTPException(400, "expected an SDP offer and a session token")
    try:
        call_id, answer = await attach_call(token, sdp)
    except SessionError as e:
        raise HTTPException(e.status, {"code": e.code, "message": e.message}) from e
    return Response(content=answer, status_code=201, media_type="application/sdp",
                    headers={"Location": f"/api/realtime/calls/{call_id}"})


@router.get("/api/session/{session_id}/state", tags=["session"])
@limiter.limit("60/minute")
async def get_state(request: Request, session_id: uuid.UUID,
                    x_session_token: Annotated[str | None, Header()] = None) -> Any:
    _auth(session_id, x_session_token)
    if session_id not in runtimes and not await store.is_resumable(session_id):
        raise HTTPException(401, "that conversation has finished")  # ending it revokes the token's read access
    rt = await snapshot_runtime(session_id)
    if rt is None:
        raise HTTPException(404, "unknown session")
    snap = await rt.build_snapshot()
    return {"live": session_id in runtimes, "resumable": await store.is_resumable(session_id),
            "snapshot": snap.model_dump(mode="json")}


@router.post("/api/session/{session_id}/end", tags=["session"])
async def end_session(
    session_id: uuid.UUID, x_session_token: Annotated[str | None, Header()] = None
) -> dict[str, bool]:
    _auth(session_id, x_session_token)
    pending.pop(session_id, None)
    if rt := runtimes.get(session_id):
        await rt.end("user")
    await store.finish_session(session_id)  # also finishes a conversation that was only interrupted
    return {"ended": True}  # idempotent


@router.post("/api/session/{session_id}/text", response_model=TextOut, tags=["session"])
@limiter.limit("30/minute")
async def post_text(request: Request, session_id: uuid.UUID, body: TextBody,
                    x_session_token: Annotated[str | None, Header()] = None,
                    x_eval_key: Annotated[str | None, Header()] = None) -> TextOut:
    _auth(session_id, x_session_token)
    rt = runtimes.get(session_id)
    if rt is None:
        raise HTTPException(409, "session not live")
    text = "".join(ch for ch in body.text if ch.isprintable()).strip()  # input hygiene: strip control chars
    if not text:
        raise HTTPException(422, "empty message")
    if rt.seen_message(body.message_id):
        return TextOut(accepted=True)
    if rt.mode == "text":
        reply = await rt.run_turn(text_agent.chat_turn(rt, text))
        settings = get_settings()
        expected = settings.eval_key.get_secret_value() or (
            settings.admin_token.get_secret_value() if settings.app_env == "local" else "")
        trace = None
        if x_eval_key and expected and hmac.compare_digest(x_eval_key.encode(), expected.encode()):
            trace = {"tools": list(rt.tool_trace), "guard": rt.last_guard, "ended": rt.ending}
        return TextOut(accepted=True, reply=reply, trace=trace)
    if not await rt.send_text(text, body.message_id):
        raise HTTPException(503, "assistant unavailable")
    return TextOut(accepted=True)


@router.websocket("/ws/ui/{session_id}")
async def ui_ws(ws: WebSocket, session_id: uuid.UUID) -> None:
    # The token travels as a WebSocket subprotocol: unlike a query string, it does not end up in access logs.
    offered = [p.strip() for p in ws.headers.get("sec-websocket-protocol", "").split(",")]
    token = offered[1] if len(offered) == 2 and offered[0] == UI_SUBPROTOCOL else ""
    structlog.contextvars.bind_contextvars(session_id=str(session_id))
    origin = ws.headers.get("origin")
    allowed = get_settings().cors_origins
    # Origin allowlist + signed token: blocks cross-site WebSocket hijacking (CLAUDE.md security rules).
    if (origin is not None and origin not in allowed) or not verify_token(token, session_id):
        await ws.close(code=4401)
        return
    rt = runtimes.get(session_id)
    if rt is None:
        await ws.close(code=4404)
        return
    await ws.accept(subprotocol=UI_SUBPROTOCOL)
    await rt.attach_ui(ws)
    try:
        while True:
            await rt.on_ui_message(ws, await ws.receive_text())
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        if ws.application_state != WebSocketState.DISCONNECTED:  # not just us having closed it as the session ended
            log.exception("ui_ws.error", session_id=str(session_id))
    finally:
        rt.detach_ui(ws)


@router.post("/api/session/{session_id}/lead", response_model=Ok, tags=["session"])
@limiter.limit("6/minute")
async def post_lead(request: Request, session_id: uuid.UUID, body: LeadBody,
                    x_session_token: Annotated[str | None, Header()] = None) -> Ok:
    """Callback / reservation request: the real retailer outcome of a conversation (ASSUMPTIONS A7)."""
    _auth(session_id, x_session_token)
    if not body.consent:
        raise HTTPException(422, "consent is required")
    summary = ""
    if rt := runtimes.get(session_id):
        p = rt.agg.profile
        summary = f"Budget £{p.budget_total_max or '?'}; shortlist {rt.agg.shortlist}; notes: {p.usage_notes or '-'}"
    async with SessionLocal() as db:
        vehicle_uuid = None
        if body.vehicle_id:
            tid = await tenant_id()
            v = (await get_by_short_ids(db, tid, [body.vehicle_id])).get(body.vehicle_id)
            vehicle_uuid = v.id if v else None
        db.add(Lead(session_id=session_id, vehicle_id=vehicle_uuid, kind=body.kind, name=body.name,
                    phone=body.phone, preferred_time=body.preferred_time, summary=summary, consent=True))
        await db.commit()
    if rt:  # never log the phone number (CLAUDE.md: no PII in logs/events)
        await rt.log("lead_created", {"kind": body.kind, "vehicle_id": body.vehicle_id})
    return Ok()
