"""Hybrid retrieval (ADR-0004): exact SQL filters -> semantic re-rank -> soft prefs -> diversity -> relax.

Returns everything the tool, the UI and the admin trace need. No LLM writes SQL; filters map to ORM clauses.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Float, Select, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Vehicle
from app.db.types import Float32Vector
from app.domain.search import RELAXATION_ORDER, Filters, SearchState
from app.retrieval.ranking import (
    Candidate,
    confidence,
    diversify,
    match_reasons,
    score_candidates,
    sort_candidates,
)
from app.usage.metered import MeteredClient

CARD_COLUMNS = (
    Vehicle.short_id, Vehicle.model_key, Vehicle.make, Vehicle.model, Vehicle.variant, Vehicle.year,
    Vehicle.category, Vehicle.body_type, Vehicle.fuel, Vehicle.transmission, Vehicle.mileage, Vehicle.price_gbp,
    Vehicle.colour, Vehicle.seats, Vehicle.boot_l, Vehicle.mpg, Vehicle.ev_range_mi, Vehicle.power_hp,
    Vehicle.insurance_group, Vehicle.ulez_compliant, Vehicle.status, Vehicle.ideal_for,
)


@dataclass
class SearchResult:
    state: SearchState  # the state actually used (after any relaxation)
    ranked: list[Candidate]
    total: int
    relaxed: list[str] = field(default_factory=list)
    confidence: str = "high"
    degraded: bool = False  # semantic ranking unavailable (embedding failed)
    trace: dict[str, Any] = field(default_factory=dict)


def _apply_filters(stmt: Select[Any], tenant_id: uuid.UUID, f: Filters) -> Select[Any]:
    stmt = stmt.where(Vehicle.tenant_id == tenant_id, Vehicle.status != "sold")
    if f.price_max is not None:
        stmt = stmt.where(Vehicle.price_gbp <= f.price_max)
    if f.price_min is not None:
        stmt = stmt.where(Vehicle.price_gbp >= f.price_min)
    if f.categories:
        stmt = stmt.where(Vehicle.category.in_(f.categories))
    if f.body_types:
        stmt = stmt.where(Vehicle.body_type.in_(f.body_types))
    if f.fuel:
        stmt = stmt.where(Vehicle.fuel.in_(f.fuel))
    if f.transmission:
        stmt = stmt.where(Vehicle.transmission == f.transmission)
    if f.colours:
        stmt = stmt.where(func.lower(Vehicle.colour).in_(f.colours))
    if f.seats_min is not None:
        stmt = stmt.where(Vehicle.seats >= f.seats_min)
    if f.year_min is not None:
        stmt = stmt.where(Vehicle.year >= f.year_min)
    if f.mileage_max is not None:
        stmt = stmt.where(Vehicle.mileage <= f.mileage_max)
    if f.makes:
        stmt = stmt.where(func.lower(Vehicle.make).in_([m.lower() for m in f.makes]))
    if f.ulez_only:
        stmt = stmt.where(Vehicle.ulez_compliant.is_(True))
    return stmt


def _relax_once(state: SearchState) -> tuple[SearchState, str] | None:
    f = state.filters
    for key in RELAXATION_ORDER:
        val = getattr(f, key)
        if not val:
            continue
        if key == "price_max":
            new = int(val * 1.1 // 500 * 500)
            return state.apply_delta(set_={"price_max": new}), f"budget raised to £{new:,}"
        return state.apply_delta(unset=[key]), f"dropped {key.replace('_', ' ')}"
    return None


async def _fetch(db: AsyncSession, tenant_id: uuid.UUID, state: SearchState,
                 qvec: list[float] | None) -> list[Candidate]:
    cols: list[Any] = list(CARD_COLUMNS)
    if qvec is not None:
        # sqlite-vec; a car without an embedding keeps a null similarity
        distance = func.vec_distance_cosine(func.coalesce(Vehicle.embedding, literal(qvec, Float32Vector)),
                                            literal(qvec, Float32Vector), type_=Float)
        cols.append(func.iif(Vehicle.embedding.is_not(None), 1 - distance, None, type_=Float).label("similarity"))
    stmt = _apply_filters(select(*cols), tenant_id, state.filters)
    rows = (await db.execute(stmt)).mappings().all()
    return [Candidate(row=dict(r), similarity=r.get("similarity")) for r in rows]


async def search(db: AsyncSession, tenant_id: uuid.UUID, state: SearchState, metered: MeteredClient,
                 session_id: uuid.UUID | None = None, semantic_enabled: bool = True,
                 max_relax_steps: int = 3) -> SearchResult:
    t0 = time.perf_counter()
    qvec: list[float] | None = None
    degraded = False
    embed_ms = 0
    if state.query and semantic_enabled:
        te = time.perf_counter()
        qvec = await metered.embed_query(state.query, session_id=session_id)
        embed_ms = round((time.perf_counter() - te) * 1000)
        degraded = qvec is None

    used = state
    relaxed: list[str] = []
    cands = await _fetch(db, tenant_id, used, qvec)
    while not cands and len(relaxed) < max_relax_steps:
        step = _relax_once(used)
        if step is None:
            break
        used, note = step
        relaxed.append(note)
        cands = await _fetch(db, tenant_id, used, qvec)

    score_candidates(cands, used)
    ranked = diversify(sort_candidates(cands, used))
    for c in ranked:
        c.reasons = match_reasons(c, used)
    conf = confidence(cands, used)
    sims = [c.similarity for c in cands if c.similarity is not None]
    return SearchResult(
        state=used, ranked=ranked, total=len(cands), relaxed=relaxed,
        confidence=conf if not degraded else "low", degraded=degraded,
        trace={  # -> retrieval span (admin + Langfuse)
            "query": state.query, "filters": used.filters.model_dump(exclude_defaults=True),
            "candidates": len(cands), "relaxed": relaxed, "confidence": conf, "degraded": degraded,
            "top": [{"id": c.row["short_id"], "score": round(c.score, 4),
                     "sim": round(c.similarity, 4) if c.similarity is not None else None} for c in ranked[:8]],
            "sim_max": round(max(sims), 4) if sims else None,
            "embed_ms": embed_ms, "total_ms": round((time.perf_counter() - t0) * 1000),
        },
    )
