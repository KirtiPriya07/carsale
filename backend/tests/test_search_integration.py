"""Integration: real Postgres (seeded), fake embedder -> deterministic, no paid API calls."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app.db.base import SessionLocal
from app.db.models import Tenant, Vehicle
from app.domain.search import SearchState
from app.retrieval.service import search

pytestmark = pytest.mark.integration


class FakeMetered:
    """Returns a stored vehicle's own embedding as the 'query' vector (or None to simulate an outage)."""

    def __init__(self, vec: list[float] | None) -> None:
        self.vec = vec
        self.calls = 0

    async def embed_query(self, text: str, session_id: Any = None, timeout_s: float = 1.5) -> list[float] | None:
        self.calls += 1
        return self.vec


async def _tenant() -> uuid.UUID:
    async with SessionLocal() as db:
        tid = await db.scalar(select(Tenant.id).where(Tenant.slug == "northgate"))
    if tid is None:
        pytest.skip("DB not seeded (run scripts/seed.py)")
    return tid


async def _embedding_of(model_key: str) -> list[float]:
    async with SessionLocal() as db:
        v = await db.scalar(select(Vehicle.embedding).where(Vehicle.model_key == model_key).limit(1))
    return list(v)


async def test_hard_filters_are_exact() -> None:
    tid = await _tenant()
    state = SearchState().apply_delta(set_={"price_max": 15000, "transmission": "automatic", "seats_min": 7})
    async with SessionLocal() as db:
        res = await search(db, tid, state, FakeMetered(None))  # type: ignore[arg-type]
    assert res.total > 0
    for c in res.ranked:
        assert c.row["price_gbp"] <= 15000 and c.row["transmission"] == "automatic" and c.row["seats"] >= 7


async def test_colour_filter_shows_only_that_colour() -> None:
    tid = await _tenant()
    async with SessionLocal() as db:
        res = await search(db, tid, SearchState().apply_delta(set_={"colours": ["black"]}), FakeMetered(None))  # type: ignore[arg-type]
    assert res.total > 0 and {c.row["colour"] for c in res.ranked} == {"Black"}


async def test_semantic_rerank_puts_closest_model_first() -> None:
    tid = await _tenant()
    vec = await _embedding_of("mazda-mx-5")
    async with SessionLocal() as db:
        res = await search(db, tid, SearchState(query="roof down summer fun"), FakeMetered(vec))  # type: ignore[arg-type]
    assert res.ranked[0].row["model_key"] == "mazda-mx-5"
    assert res.confidence == "high"
    assert res.trace["candidates"] == res.total


async def test_diversity_in_top_results() -> None:
    tid = await _tenant()
    vec = await _embedding_of("volkswagen-touran")
    async with SessionLocal() as db:
        res = await search(db, tid, SearchState(query="seven seats"), FakeMetered(vec))  # type: ignore[arg-type]
    top6 = [c.row["model_key"] for c in res.ranked[:6]]
    assert max(top6.count(k) for k in set(top6)) <= 2


async def test_zero_results_relaxes_in_order_and_reports_it() -> None:
    tid = await _tenant()
    state = SearchState().apply_delta(set_={"price_max": 6000, "mileage_max": 5000, "makes": ["Bmw"]})
    async with SessionLocal() as db:
        res = await search(db, tid, state, FakeMetered(None))  # type: ignore[arg-type]
    assert res.relaxed, "should relax when nothing matches"
    assert res.relaxed[0].startswith("dropped mileage")


async def test_embedding_outage_degrades_to_filters() -> None:
    tid = await _tenant()
    async with SessionLocal() as db:
        res = await search(db, tid, SearchState(query="good for a dog"), FakeMetered(None))  # type: ignore[arg-type]
    assert res.degraded and res.total == 242 and res.confidence == "low"
