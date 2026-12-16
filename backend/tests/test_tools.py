"""Tool tests: registry validation, hallucinated ids, compare, finance, profile -> search, UI actions."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import yaml
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Tenant
from app.domain import finance
from app.domain.session import SessionAggregate
from app.tools import catalog_tools  # noqa: F401  (registers tools)
from app.tools.base import ToolContext, registry

pytestmark = pytest.mark.integration
POLICY = {"apr_percent": 9.9, "term_months": 48, "deposit_percent": 10, "label": "Rep", "disclaimer": "x"}


class NoEmbed:
    async def embed_query(self, *a: Any, **k: Any) -> None:
        return None


async def _agg() -> SessionAggregate:
    async with SessionLocal() as db:
        tid = await db.scalar(select(Tenant.id).where(Tenant.slug == "northgate"))
    if tid is None:
        pytest.skip("DB not seeded")
    s = get_settings()
    tenant = yaml.safe_load((s.tenants_dir / "northgate.yaml").read_text(encoding="utf-8"))
    return SessionAggregate(session_id=uuid.uuid4(), tenant_id=tid, tenant=tenant)


async def _run(agg: SessionAggregate, name: str, args: dict[str, Any], said: str = "", ava: str = "") -> Any:
    async with SessionLocal() as db:
        ctx = ToolContext(db=db, agg=agg, metered=NoEmbed(), buyer_lines=[said], ava_said=ava)  # type: ignore[arg-type]
        return await registry.run(name, args, ctx)


async def test_update_search_emits_results_and_compact_model_view() -> None:
    agg = await _agg()
    out = await _run(agg, "update_search", {"set": {"price_max": 20000, "body_types": ["suv"]}})
    assert out.ok, out.error
    assert out.result.ui_actions[0].type == "SET_RESULTS"
    assert len(out.output["results"]) <= 6
    assert all(r["price"] <= 20000 for r in out.output["results"])
    assert agg.screen.grid_ids == agg.last_result_ids
    # second call keeps the first constraint (delta semantics)
    out2 = await _run(agg, "update_search", {"set": {"transmission": "automatic"}})
    assert "Under £20,000" in out2.output["filters"] and "Automatic" in out2.output["filters"]


async def test_explicit_nulls_are_treated_as_omitted() -> None:
    """Realtime models send "fuel": null / "unset": null for optional params; that must not fail validation."""
    agg = await _agg()
    out = await _run(agg, "update_search", {"set": {"price_max": 20000, "fuel": None}, "unset": None,
                                            "query": None, "sort": None})
    assert out.ok, out.error
    assert agg.search.filters.price_max == 20000 and agg.search.filters.fuel == []


async def test_query_nested_in_set_is_hoisted() -> None:
    agg = await _agg()
    out = await _run(agg, "update_search", {"set": {"price_max": 25000, "query": "good for a dog"}})
    assert out.ok, out.error
    assert agg.search.query == "good for a dog" and agg.search.filters.price_max == 25000


async def test_hallucinated_id_rejected_with_hint() -> None:
    agg = await _agg()
    await _run(agg, "update_search", {"set": {"price_max": 15000}})
    out = await _run(agg, "get_vehicle_details", {"id": "V999"})
    assert not out.ok and "V999" in out.error and agg.last_result_ids[0] in out.error


async def test_bad_args_return_validation_message() -> None:
    agg = await _agg()
    out = await _run(agg, "compare_vehicles", {"ids": ["V001"]})
    assert not out.ok and "Invalid arguments" in out.error
    out = await _run(agg, "update_search", {"set": {"fuel": ["steam"]}})
    assert not out.ok
    out = await _run(agg, "nope", {})
    assert not out.ok and "Unknown tool" in out.error


async def test_compare_has_code_computed_winners() -> None:
    agg = await _agg()
    out = await _run(agg, "compare_vehicles", {"ids": ["V001", "V002"]})
    assert out.ok
    action = out.result.ui_actions[0]
    assert action.type == "OPEN_COMPARE" and len(action.rows) > 5
    assert out.output["best"]["Price"] in ("V001", "V002")
    assert agg.screen.overlay == "compare"


async def test_back_restores_previous_screen() -> None:
    agg = await _agg()
    await _run(agg, "update_search", {"set": {"price_max": 15000}})
    await _run(agg, "compare_vehicles", {"ids": agg.last_result_ids[:2]})
    await _run(agg, "ui_back", {})
    assert agg.screen.overlay == "none"


async def test_new_results_or_close_view_clear_an_open_comparison() -> None:
    agg = await _agg()
    await _run(agg, "update_search", {"set": {"price_max": 15000}})
    ids = agg.last_result_ids[:2]
    out = await _run(agg, "compare_vehicles", {"ids": ids})
    assert "favourites" in out.output["then"]
    out = await _run(agg, "close_view", {})
    assert out.result.ui_actions[0].type == "CLOSE_OVERLAY" and agg.screen.overlay == "none"
    await _run(agg, "compare_vehicles", {"ids": ids})
    await _run(agg, "update_buyer_profile", {"budget_total_max": 12000})  # "too expensive" changes the results
    assert agg.screen.overlay == "none"
    await _run(agg, "request_human_handoff", {"reason": "test drive"})
    await _run(agg, "update_search", {"set": {"price_max": 20000}})
    assert agg.screen.overlay == "handoff"  # a form being filled in stays


async def test_no_favourite_offer_for_saved_cars() -> None:
    agg = await _agg()
    agg.shortlist = ["V001"]
    out = await _run(agg, "get_vehicle_details", {"id": "V001"})
    assert "then" not in out.output


async def test_car_is_saved_only_when_the_buyer_agrees() -> None:
    agg = await _agg()
    offer = "Would you like me to save it to your favourites?"
    out = await _run(agg, "shortlist_add", {"id": "V001"}, said="I really like that one", ava=offer)
    assert not out.ok and "NOT saved" in out.error and agg.shortlist == []
    out = await _run(agg, "shortlist_add", {"id": "V001"}, said="yes please", ava=offer)
    assert out.ok and agg.shortlist == ["V001"]


async def test_invented_name_is_not_saved_and_the_known_one_stays() -> None:
    agg = await _agg()
    out = await _run(agg, "update_buyer_profile", {"name": "Zoe", "seats_min": 5}, said="What is my name?")
    assert out.ok and agg.profile.name is None and agg.profile.seats_min == 5
    assert "do not know" in out.output["name_note"] and [e["field"] for e in out.result.events] == ["seats_min"]
    await _run(agg, "update_buyer_profile", {"name": "Camila"}, said="call me Camila")
    out = await _run(agg, "update_buyer_profile", {"name": "Zoe"}, said="I'm not Zoe")
    assert agg.profile.name == "Camila" and "still Camila" in out.output["name_note"]


async def test_profile_monthly_budget_becomes_price_filter() -> None:
    agg = await _agg()
    out = await _run(agg, "update_buyer_profile", {"name": "Sam", "budget_monthly_max": 300,
                                                   "colours_avoid": ["white"]}, said="I'm Sam, 300 a month, no white")
    assert out.ok
    expected = finance.max_price_for_monthly(300, agg.tenant["policies"]["finance_example"])
    assert agg.search.filters.price_max == expected
    assert agg.search.prefs.colours_avoid == ["white"]
    assert agg.profile.name == "Sam"
    assert "monthly_note" in out.output
    assert {e["field"] for e in out.result.events} == {"name", "budget_monthly_max", "colours_avoid"}


async def test_select_returns_finance_example() -> None:
    agg = await _agg()
    out = await _run(agg, "select_vehicle", {"id": "V001"})
    assert out.ok
    fin = out.result.ui_actions[0].finance
    assert fin.deposit_gbp + fin.monthly_gbp * fin.term_months == fin.total_payable_gbp


def test_finance_round_trip() -> None:
    price = finance.max_price_for_monthly(300, POLICY)
    assert finance.example(price, POLICY).monthly_gbp <= 300
