"""Usage ledger writer. The database is the enforcement source of truth (budgets never depend on Langfuse)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert

from app.db.base import SessionLocal
from app.db.models import UsageEvent
from app.db.types import utcnow
from app.usage.pricing import cost_usd

log = structlog.get_logger()


@dataclass
class Usage:
    provider: str
    model: str
    purpose: str
    response_id: str  # idempotency key
    session_id: uuid.UUID | None = None
    input_text: int = 0
    input_audio: int = 0
    input_cached: int = 0
    output_text: int = 0
    output_audio: int = 0
    trusted: bool = True

    @property
    def total_tokens(self) -> int:
        return self.input_text + self.input_audio + self.output_text + self.output_audio

    @property
    def cost(self) -> float:
        return cost_usd(self.model, input_text=self.input_text, input_audio=self.input_audio,
                        input_cached=self.input_cached, output_text=self.output_text,
                        output_audio=self.output_audio)


_unwritten: dict[str, Usage] = {}  # rows the database refused; retried before any new session is admitted
MAX_UNWRITTEN = 500


async def record(u: Usage) -> None:
    """Idempotent by response_id. Never raises: losing the database must not break a conversation in progress."""
    if not await _write(u) and len(_unwritten) < MAX_UNWRITTEN:
        _unwritten[u.response_id] = u


async def flush_unwritten() -> bool:
    """False while spend is still unrecorded: the budget cannot be trusted, so nothing new should start."""
    for key, u in list(_unwritten.items()):
        if not await _write(u):
            return False
        _unwritten.pop(key, None)
    return True


async def _write(u: Usage) -> bool:
    try:
        async with SessionLocal() as db:
            await db.execute(
                insert(UsageEvent)
                .values(session_id=u.session_id, provider=u.provider, model=u.model, purpose=u.purpose,
                        response_id=u.response_id, input_text=u.input_text, input_audio=u.input_audio,
                        input_cached=u.input_cached, output_text=u.output_text, output_audio=u.output_audio,
                        cost_usd=u.cost, trusted=u.trusted)
                .on_conflict_do_nothing(index_elements=["response_id"])
            )
            await db.commit()
    except Exception:  # noqa: BLE001
        log.exception("usage.record_failed", response_id=u.response_id, purpose=u.purpose)
        return False
    return True


async def spend_today_usd() -> float:
    midnight = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    async with SessionLocal() as db:
        total = await db.scalar(
            select(func.coalesce(func.sum(UsageEvent.cost_usd), 0)).where(
                UsageEvent.created_at >= midnight
            )
        )
    return float(total or 0)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"
