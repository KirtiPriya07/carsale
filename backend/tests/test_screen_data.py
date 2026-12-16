"""Ava is told about every car the buyer can see (seeded DB)."""

from __future__ import annotations

from app.protocol.ui import UIEvent
from tests.test_config_lock import _runtime
from tests.test_tools import _agg, _run


async def test_search_result_covers_the_whole_grid() -> None:
    agg = await _agg()
    out = await _run(agg, "update_search", {"set": {"seats_min": 7}})
    told = " ".join([*(r["id"] for r in out.output["results"]), *out.output["also_on_screen"]])
    assert len(agg.screen.grid_ids) > 6 and all(i in told for i in agg.screen.grid_ids)


async def test_cars_only_the_browser_knows_about_are_named_from_the_database() -> None:
    agg = await _agg()
    await _run(agg, "update_search", {"set": {"seats_min": 7}})
    shown = list(agg.screen.grid_ids)
    rt, _, _ = _runtime()
    rt.agg = agg
    rt.agg.screen = rt.agg.screen.model_copy(update={"grid_ids": []})  # a server that had lost track
    await rt.on_user_event(UIEvent(cseq=1, type="viewport", payload={
        "grid": shown, "ids": [], "part": [], "columns": 4, "rev": 0}))
    assert all(f"{cid} 2" in rt.screen_note() for cid in shown)  # id followed by the year
