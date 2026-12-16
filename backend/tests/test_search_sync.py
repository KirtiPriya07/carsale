"""ADR-0039: one search state. Whoever changes it, the screen is told every value, and server state equals what the
filter controls show. Real Postgres, no provider calls (no free-text queries)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from app.domain.search import Filters
from app.protocol.ui import SearchView, UIEvent
from app.realtime.runtime import runtimes
from app.realtime.session_service import prepare_session
from tests.test_resume import created  # noqa: F401  (fixture: seeded DB, sessions cleaned up)
from tests.test_tools import _agg, _run

pytestmark = pytest.mark.integration

SAMPLES: dict[str, Any] = {
    "price_max": 200_000, "price_min": 5_000, "categories": ["sports_luxury"], "body_types": ["suv", "estate"],
    "fuel": ["petrol", "hybrid"], "transmission": "automatic", "seats_min": 5, "year_min": 2018,
    "mileage_max": 90_000, "makes": ["Bmw"], "ulez_only": True, "colours": ["black"],
}


def test_every_filter_has_a_sample() -> None:
    assert set(SAMPLES) == set(Filters.model_fields)


@pytest.mark.parametrize("field", sorted(SAMPLES))
async def test_any_filter_the_assistant_sets_reaches_the_screen(field: str) -> None:
    out = await _run(await _agg(), "update_search", {"set": {field: SAMPLES[field]}})
    assert out.ok, out.error
    assert getattr(out.result.ui_actions[0].search.filters, field) == SAMPLES[field]


async def test_a_requested_finish_is_flagged_as_unknown_to_the_model() -> None:
    agg = await _agg()
    agg.search = agg.search.model_copy(update={"query": "matt black"})
    out = await _run(agg, "update_search", {"set": {"colours": ["black"]}})
    assert out.ok and "finish" in out.result.model_view


async def test_a_profile_change_that_filters_also_moves_the_screen() -> None:
    agg = await _agg()
    out = await _run(agg, "update_buyer_profile", {"fuel": ["diesel"]})
    assert out.result.ui_actions[0].search.filters.fuel == ["diesel"]
    assert agg.screen.grid_ids == agg.last_result_ids
    assert (await _run(agg, "update_buyer_profile", {"name": "Sam"})).result.ui_actions == []


class Screen:
    def __init__(self) -> None:
        self.got: list[dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.got.append(json.loads(text))

    def results(self) -> list[dict[str, Any]]:
        return [m for m in self.got if m["payload"]["type"] == "SET_RESULTS"]


async def _start(created: list[uuid.UUID], search: SearchView | None = None) -> tuple[Any, Screen]:  # noqa: F811
    out = await prepare_session("text", None, "127.0.0.1", search=search)
    sid = uuid.UUID(out["session_id"])
    created.append(sid)
    screen = Screen()
    runtimes[sid].sockets.add(screen)  # type: ignore[arg-type]
    return runtimes[sid], screen


async def _click(rt: Any, screen: Screen, cseq: int, delta: dict[str, Any]) -> None:
    await rt.on_ui_message(screen, json.dumps({"kind": "ui.search", "cseq": cseq, "delta": delta}))


async def test_filters_set_by_hand_come_into_the_session(created: list[uuid.UUID]) -> None:  # noqa: F811
    by_hand = SearchView(filters=Filters(transmission="automatic", price_max=30_000), sort="price_asc")
    rt, _ = await _start(created, by_hand)
    snap = (await rt.build_snapshot()).payload
    assert snap.search == by_hand and snap.vehicles and all(v.transmission == "automatic" for v in snap.vehicles)


async def test_a_filter_control_changes_the_session_search(created: list[uuid.UUID]) -> None:  # noqa: F811
    rt, screen = await _start(created)
    await _click(rt, screen, 1, {"set": {"fuel": ["diesel"]}, "sort": "year_desc"})
    await _click(rt, screen, 1, {"set": {"fuel": ["petrol"]}})  # a replayed number is ignored
    await _click(rt, screen, 2, {"unset": ["fuel"], "sort": "relevance"})
    first, last = screen.results()
    assert first["payload"]["search"]["filters"]["fuel"] == ["diesel"] and first["caused_by"]["user_event_cseq"] == 1
    assert last["payload"]["search"] == SearchView().model_dump(mode="json")
    assert rt.agg.search.filters.fuel == [] and rt.agg.search.sort == "relevance"


async def test_an_offered_search_changes_nothing_until_accepted(created: list[uuid.UUID]) -> None:  # noqa: F811
    rt, screen = await _start(created)
    rt._superseded = lambda call_id: True  # noqa: SLF001 - the buyer talked over the reply that asked for it
    await rt.execute_tool("c1", "update_search", json.dumps({"set": {"fuel": ["electric"]}}))
    assert screen.results()[-1]["mode"] == "suggest" and rt.agg.search.filters.fuel == []
    await rt.on_user_event(UIEvent(cseq=1, type="suggestion_accept"))
    assert rt.agg.search.filters.fuel == ["electric"]
    await rt.execute_tool("c2", "update_search", json.dumps({"set": {"fuel": ["diesel"]}}))
    await _click(rt, screen, 2, {"set": {"transmission": "automatic"}})  # the buyer moved on: the offer is stale
    await rt.on_user_event(UIEvent(cseq=3, type="suggestion_accept"))
    assert rt.agg.search.filters.fuel == ["electric"] and rt.agg.search.filters.transmission == "automatic"
