"""FastAPI application entry point."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import structlog
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from asgi_correlation_id import CorrelationIdMiddleware, correlation_id
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.admin.setup import setup_admin
from app.api import session as session_api
from app.api import vehicles as vehicles_api
from app.core.config import BACKEND_ROOT, get_settings
from app.db.base import SessionLocal, engine
from app.db.models import Tenant
from app.events.bus import bus
from app.guard.limits import limiter
from app.observability.langfuse_sink import LangfuseSink
from app.realtime import persistence  # noqa: F401  (registers the event-log subscriber)
from app.realtime.session_service import reaper_loop, shutdown_all

log = structlog.get_logger()


def _request_id(_: Any, __: str, event: Any) -> Any:
    if rid := correlation_id.get():
        event["request_id"] = rid
    return event


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    structlog.configure(
        processors=[structlog.contextvars.merge_contextvars, _request_id, structlog.processors.add_log_level,
                    structlog.processors.format_exc_info,
                    structlog.processors.TimeStamper(fmt="iso"), structlog.processors.JSONRenderer()],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
    )


def _init_sentry() -> None:
    s = get_settings()
    if s.sentry_enabled and s.sentry_dsn:
        import sentry_sdk

        sentry_sdk.init(dsn=s.sentry_dsn, traces_sample_rate=0.1,
                        environment=s.app_env)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    _configure_logging()
    _init_sentry()
    sink = LangfuseSink()  # no-op unless LANGFUSE_ENABLED + keys; a Langfuse outage never affects a conversation
    if sink.enabled:
        bus.subscribe(sink)
    reaper = asyncio.create_task(reaper_loop(), name="reaper")
    yield
    reaper.cancel()
    await shutdown_all()  # sessions end first, so their last events are published
    await bus.drain()
    sink.flush()


app = FastAPI(title="Carsale Voice Assistant", version="0.1.0", lifespan=lifespan,
              docs_url="/docs" if get_settings().app_env == "local" else None, redoc_url=None)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins, allow_credentials=True,
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type", "X-Session-Token"])
access = structlog.get_logger("access")


async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
    cause = str(getattr(exc, "orig", "")).split("\n")[0][:160]  # first line only: later lines can quote row values
    log.error("database.unavailable", path=request.url.path, error=type(exc).__name__, cause=cause)
    return JSONResponse({"detail": {"code": "database_unavailable",
                                    "message": "We're having trouble reaching our systems. Please try again shortly."}},
                        status_code=503, headers={"Retry-After": "15"})


for _failure in (SQLAlchemyError, ConnectionError):  # asyncpg raises a plain OSError when nothing is listening
    app.add_exception_handler(_failure, database_unavailable)


@app.middleware("http")
async def security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    began = time.perf_counter()
    resp = await call_next(request)
    path = request.url.path  # never the query string
    if path not in ("/healthz", "/readyz"):
        access.info("http", method=request.method, path=path, status=resp.status_code,
                    ms=round((time.perf_counter() - began) * 1000))
    if not path.startswith(("/admin", "/docs", "/openapi")):  # those pages load their own scripts and styles
        resp.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    if get_settings().app_env != "local":
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store")
    return resp


app.add_middleware(CorrelationIdMiddleware)  # outermost: every log line of a request shares an X-Request-ID
app.include_router(session_api.router)
app.include_router(vehicles_api.router)
setup_admin(app)  # /admin (sqladmin): auth, tables, overview, transcripts


@app.get("/healthz")
async def healthz() -> dict[str, bool]:
    """Liveness: the process answers. Says nothing about dependencies, so a database blip never restarts us."""
    return {"ok": True}


def _migration_head() -> str | None:
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


@app.get("/readyz")
async def readyz(response: Response) -> dict[str, Any]:
    """Readiness: database reachable, schema at the head migration, tenant seeded."""
    checks = {"database": False, "migrated": False, "seeded": False}
    try:
        async with engine.connect() as conn:
            current = await conn.run_sync(lambda c: MigrationContext.configure(c).get_current_revision())
        checks["database"] = True
        checks["migrated"] = current == await asyncio.to_thread(_migration_head)
        async with SessionLocal() as db:
            checks["seeded"] = await db.scalar(
                select(Tenant.id).where(Tenant.slug == get_settings().tenant_slug)) is not None
    except Exception:  # noqa: BLE001
        log.exception("readyz.failed")
    ok = all(checks.values())
    response.status_code = 200 if ok else 503
    return {"ok": ok, **checks}
