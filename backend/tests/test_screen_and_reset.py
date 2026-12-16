"""Start over, and "which car is that": both decided by code (domain/intent.py, domain/layout.py)."""

from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest

from app.domain.intent import wants_reset
from app.domain.layout import describe_rows, scroll_position
from app.domain.search import Filters, SearchDelta, SearchState
from app.domain.session import BuyerProfileData, forget_needs
from app.protocol.ui import ScreenState, UIEvent, VehicleCard
from tests.test_config_lock import FakeSideband, _runtime


@pytest.mark.parametrize("said", [
    "Can you remove all the previous options I was looking for because now I just want a red car",
    "Yeah, I just reset everything like body, fuel, gearbox, everything.",
    "reset every filter",
    "Clear all the filters please",
    "let's start over",
    "forget everything, show me something red",
])
def test_asking_to_start_over_is_recognised(said: str) -> None:
    assert wants_reset(said)


@pytest.mark.parametrize("said", [
    "forget the price limit",
    "can you reset the budget to 20k",
    "don't reset everything",
    "clear everything except my budget",
    "remove all cars from my shortlist",
    "remove all the red cars from my favourites",
    "does it have all the options",
    "",
])
def test_one_filter_or_another_list_is_not_a_reset(said: str) -> None:
    assert not wants_reset(said)


def test_clear_all_drops_everything_then_applies_the_new_wish() -> None:
    old = SearchState(filters=Filters(price_max=12000, fuel=["diesel"], transmission="manual", seats_min=7),
                      query="for the dog", sort="price_asc")
    new = old.apply(SearchDelta(clear_all=True, set=Filters(colours=["red"])))
    assert new == SearchState(filters=Filters(colours=["red"]))


def test_forgetting_needs_keeps_the_name() -> None:
    had = BuyerProfileData(name="Priya", budget_total_max=12000, fuel=["diesel"], colours_avoid=["white"])
    assert forget_needs(had) == BuyerProfileData(name="Priya")


def test_positions_follow_the_rows_on_screen() -> None:
    ids = [f"V{i:03d}" for i in range(1, 10)]
    note = describe_rows(ids, ids[4:], 4, {i: f"car-{i}" for i in ids})  # first row scrolled off
    assert "TOP row: [L1 R4] V005" in note and "[L2 R3] V006" in note
    assert "BOTTOM row: [L1 R1] V009" in note and "V001" not in note


def test_cars_on_screen_are_counted_by_code_fully_and_partly() -> None:
    ids = [f"V{i:03d}" for i in range(1, 25)]
    assert scroll_position(ids, ids[4:16], ids[12:16]) == (
        "12 cars on their screen: 8 fully and 4 only partly (cut off); #5 to #16 of 24; 4 above, 8 below")
    assert "all of them fully; #21 to #24 of 24; 20 above, 0 below" in scroll_position(ids, ids[20:])
    assert scroll_position(ids, []).startswith("no car is visible")


def test_one_column_is_numbered_top_to_bottom() -> None:
    note = describe_rows(["V001", "V002"], ["V001", "V002"], 1, {"V001": "a", "V002": "b"})
    assert note == "one column, top to bottom: 1) V001 a; 2) V002 b"


def _card(cid: str, model: str = "Sorento") -> VehicleCard:
    return VehicleCard(id=cid, make="Kia", model=model, variant="x", year=2022, price_gbp=20_000, mileage=1,
                       fuel="diesel", transmission="manual", body_type="suv", colour="Red", seats=7, image="/x")


def test_the_note_names_every_car_in_the_grid_not_just_those_in_view() -> None:
    rt, _, _ = _runtime()
    ids = [f"V{i:03d}" for i in range(1, 25)]
    rt._cards = {i: _card(i, f"M{i}") for i in ids}
    rt.agg.screen = ScreenState(grid_ids=ids, visible_ids=ids[:4], columns=4)
    note = rt.screen_note()
    assert "#24 V024 2022 Kia MV024" in note and all(i in note for i in ids)


async def test_viewport_event_updates_the_note_and_ignores_unknown_cars() -> None:
    rt, sb, _ = _runtime()
    rt.agg.screen = ScreenState(grid_ids=["V001", "V002"])
    rt._cards = {i: _card(i) for i in ("V001", "V002")}
    before = rt.last_activity
    await rt.on_user_event(UIEvent(cseq=1, type="viewport", payload={
        "grid": ["V001", "V002", "V999"], "ids": ["V002", "V999"], "part": ["V002"], "columns": 4, "rev": 0}))
    assert rt.agg.screen.visible_ids == ["V002"] and rt.agg.screen.columns == 4
    assert rt.agg.screen.partial_ids == ["V002"]
    assert rt.last_activity == before  # scrolling is not talking
    assert any(e.get("type") == "conversation.item.create" for e in cast(FakeSideband, sb).sent)


async def test_updates_arriving_together_leave_exactly_one_note() -> None:
    rt, sb, _ = _runtime()
    rt._cards = {i: _card(i) for i in ("V001", "V002", "V003")}
    live: set[str] = set()

    async def send(event: dict[str, Any]) -> bool:
        await asyncio.sleep(0)  # let the other update run in between, as a socket write does
        if event["type"] == "conversation.item.create":
            live.add(event["item"]["id"])
        elif event["type"] == "conversation.item.delete":
            live.discard(event["item_id"])
        return True

    sb.send = send  # type: ignore[method-assign]

    async def scroll(cid: str) -> None:
        rt.agg.screen = ScreenState(grid_ids=[cid], visible_ids=[cid], columns=4)
        await rt.inject_screen_note()

    await asyncio.gather(*(scroll(i) for i in ("V001", "V002", "V003")))
    assert len(live) == 1


def test_an_unmeasured_screen_is_never_reported_as_empty() -> None:
    rt, _, _ = _runtime()
    rt._cards = {"V001": _card("V001")}
    rt.agg.screen = ScreenState(grid_ids=["V001"])
    assert "scroll: not measured yet" in rt.screen_note() and "no car is visible" not in rt.screen_note()


async def test_a_report_of_the_old_results_cannot_replace_the_new_ones() -> None:
    rt, _, _ = _runtime()
    rt._cards = {i: _card(i) for i in ("V001", "V002")}
    rt.agg.screen = ScreenState(grid_ids=["V002"])
    rt._results_seq = 7  # the new results went out as action 7
    old = {"grid": ["V001"], "ids": ["V001"], "part": [], "columns": 4, "rev": 3}
    await rt.on_user_event(UIEvent(cseq=1, type="viewport", payload=old))
    assert rt.agg.screen.grid_ids == ["V002"] and rt.agg.screen.columns == 0
    await rt.on_user_event(UIEvent(cseq=2, type="viewport", payload={**old, "grid": ["V002"], "ids": [], "rev": 7}))
    assert rt.agg.screen.columns == 4
