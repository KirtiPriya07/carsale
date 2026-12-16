"""The reset the buyer asked for happens whether or not the model does it (seeded DB)."""

from __future__ import annotations

from app.domain.search import SearchState
from app.tools.base import registry
from tests.test_tools import _agg, _run


async def test_clear_all_shows_red_cars_that_old_filters_were_hiding() -> None:
    agg = await _agg()
    await _run(agg, "update_search", {"set": {"price_max": 12000, "fuel": ["diesel"], "transmission": "manual",
                                              "seats_min": 7}})
    agg.profile = agg.profile.model_copy(update={"name": "Priya", "fuel": ["diesel"]})
    out = await _run(agg, "update_search", {"clear_all": True, "set": {"colours": ["red"]}})
    assert out.ok, out.error
    assert out.output["filters"] == ["Red"] and out.output["total"] > 0 and "cleared" in out.output
    assert agg.profile.fuel == [] and agg.profile.name == "Priya"
    assert agg.search == SearchState.model_validate({"filters": {"colours": ["red"]}})


def test_the_model_is_told_about_clear_all() -> None:
    spec = next(d for d in registry.realtime_definitions() if d["name"] == "update_search")
    assert "clear_all" in spec["parameters"]["properties"]
