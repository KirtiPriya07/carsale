"""Model-facing tools. Descriptions are prompt text: precise, short, byte-stable.

Rules enforced here (not in the prompt): ids must exist, compare takes 2-3, facts come from DB,
model views stay compact, every screen change is a typed UI action.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain import finance
from app.domain.compare import compare
from app.domain.consent import may_save_car, name_given
from app.domain.search import Filters, SearchDelta, SearchState, coerce_price
from app.domain.session import forget_needs
from app.protocol.ui import (
    Back,
    CloseOverlay,
    FocusVehicle,
    OpenCompare,
    OpenDetail,
    OpenGallery,
    OpenHandoffForm,
    OpenSelection,
    ScreenState,
    ShortlistSet,
)
from app.repo.vehicles import get_by_short_ids, images_for, name_of, photos_for
from app.retrieval.apply import apply_search
from app.tools.base import ToolContext, ToolError, ToolResult, registry

ID = Field(pattern=r"^V\d{3}$", description="Vehicle id like V042, from search results")
MODEL_RESULTS = 6  # cars described to the model


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _labels(search: SearchState) -> list[str]:
    return [c["label"] for c in search.active_chips()]


def _offer_favourite(ctx: ToolContext, ids: list[str]) -> dict[str, str]:
    """A reminder in the tool result, where the model reads it at the moment it matters."""
    if all(i in ctx.agg.shortlist for i in ids):
        return {}
    return {"then": "End by asking if they'd like it saved to their favourites."
            if len(ids) == 1 else "End by asking which they prefer and if they'd like it saved to their favourites."}


async def _require(ctx: ToolContext, ids: list[str]) -> dict[str, Any]:
    found = await get_by_short_ids(ctx.db, ctx.agg.tenant_id, ids)
    missing = [i for i in ids if i not in found]
    if missing:
        hint = ", ".join(ctx.agg.last_result_ids[:8]) or "none yet - call update_search first"
        raise ToolError(f"Unknown vehicle id(s) {missing}. Ids currently on screen: {hint}")
    return found


# ----------------------------------------------------------------------------- update_search
_FINISH = re.compile(r"\b(matte?|metallic|pearl(?:escent)?|satin)\b", re.IGNORECASE)


class UpdateSearchArgs(SearchDelta):

    @model_validator(mode="before")
    @classmethod
    def _hoist_misplaced(cls, data: Any) -> Any:
        """Models sometimes nest 'query'/'sort' inside 'set' (seen in the first real E2E run). Be liberal in
        what we accept: move them to the top level instead of failing a whole voice turn."""
        if isinstance(data, dict) and isinstance(data.get("set"), dict):
            inner = dict(data["set"])
            for k in ("query", "sort", "clear_all"):
                if k in inner and k not in data:
                    data = {**data, k: inner.pop(k)}
            data = {**data, "set": inner}
        if isinstance(data, dict):
            # Flat filters ({"price_max": 20000}) belong in 'set'; colours are soft preferences owned by
            # update_buyer_profile, so drop them here instead of failing the turn (seen in the golden evals).
            soft = ("colours_preferred", "colours_avoid")
            flat = {k: data[k] for k in Filters.model_fields if k in data}
            if flat:
                data = {k: v for k, v in data.items() if k not in flat}
                data["set"] = {**flat, **(data.get("set") or {})}
            data = {k: v for k, v in data.items() if k not in soft}
            if isinstance(data.get("set"), dict):
                data["set"] = {k: v for k, v in data["set"].items() if k not in soft}
            if isinstance(data.get("unset"), list):
                data["unset"] = [k for k in data["unset"] if k not in soft]
        return data


@registry.register(
    "update_search",
    "Search the inventory and update the filter controls and results grid on screen. Send only CHANGES: "
    "new/changed filters in 'set', removed ones in 'unset'. Existing filters are remembered. "
    "To reset or start over send clear_all=true (plus 'set' for anything they want afterwards); never list them "
    "in 'unset' one by one for that. "
    "\"newest\"/\"latest\" = sort year_desc (not a year filter); \"cheapest\" = sort price_asc. "
    "Prices are whole GBP in price_min/price_max (\"under 20k\" = price_max 20000; "
    "\"between 15 and 20 thousand\" = price_min 15000 + price_max 20000; \"over 30k\" = price_min 30000; "
    "\"around 20k\" = 18000-22000). "
    "A colour they ask to see (\"show me black cars\") = set colours; unset it to drop it. "
    "Use 'query' for needs that aren't filters (sporty, good for dogs, easy to park). Call with no arguments "
    "to refresh after a profile update.",
    UpdateSearchArgs,
)
async def update_search(ctx: ToolContext, a: UpdateSearchArgs) -> ToolResult:
    agg = ctx.agg
    try:
        done = await apply_search(ctx.db, agg, a, ctx.metered, semantic_enabled=ctx.semantic_enabled,
                                  close_overlay=True, highlight=3)
    except ValueError as e:
        raise ToolError(str(e)) from e
    if a.clear_all:  # or the next profile update would bring the old needs back
        agg.profile = forget_needs(agg.profile)
    res = done.result
    requested = ", ".join(_labels(done.requested))  # what the buyer ASKED for (pre-relaxation)

    model_view: dict[str, Any] = {
        "total": res.total,
        "showing": len(done.cards),
        "filters": _labels(agg.search),
        "results": [
            {"pos": i + 1, "id": c.row["short_id"], "name": name_of(c.row), "price": c.row["price_gbp"],
             "miles": c.row["mileage"], "colour": c.row["colour"], "why": c.reasons}
            for i, c in enumerate(res.ranked[:MODEL_RESULTS])
        ],
        # the rest of the grid, briefly: the buyer can see these and will name them
        "also_on_screen": [f"{c.id} {c.year} {c.make} {c.model} £{c.price_gbp}" for c in done.cards[MODEL_RESULTS:]],
        "confidence": res.confidence,
    }
    if a.clear_all:
        model_view["cleared"] = "All earlier filters and preferences are gone. Only the 'filters' listed here apply."
    if _FINISH.search(agg.search.query or ""):
        model_view["finish"] = ("Paint finish is not in our data. Say you cannot confirm it; never describe any car "
                                "as matt, metallic or pearl.")
    if res.relaxed:
        model_view["relaxed"] = res.relaxed
        model_view["note"] = "Nothing matched exactly. Tell the user what was relaxed."
    if res.confidence == "low" and res.total:
        model_view["note"] = "Weak match for their wording. Ask one clarifying question before recommending."
    if res.degraded:
        model_view["degraded"] = "semantic ranking unavailable; results are filter-only"
    if res.total == 0:
        model_view["note"] = "No cars match even after relaxing. Suggest which filter to change."
    pmax = agg.search.filters.price_max
    if pmax is not None and pmax < CHEAPEST_STOCK_GBP and not res.total:
        model_view["note"] = (f"Budget is below our cheapest stock (~£{CHEAPEST_STOCK_GBP:,}). "
                              "Say so, and offer the cheapest cars or a finance example.")

    events: list[dict[str, Any]] = []
    if res.total == 0 or res.relaxed or (res.confidence == "low" and a.query):
        events.append({"kind": "demand_gap", "raw_text": requested, "filters": res.trace["filters"],
                       "gap_kind": "no_match" if res.total == 0 or res.relaxed else "low_confidence"})
    return ToolResult(
        model_view=model_view,
        ui_actions=[done.action],
        events=events,
        trace={"retrieval": res.trace},
    )


# ----------------------------------------------------------------------------- details / focus
class VehicleArgs(_Args):
    id: str = ID


@registry.register(
    "get_vehicle_details",
    "Open a car's detail view on screen and get its full facts (features, economy, insurance group, "
    "description). Use when the user asks about one specific car.",
    VehicleArgs,
)
async def get_vehicle_details(ctx: ToolContext, a: VehicleArgs) -> ToolResult:
    v = (await _require(ctx, [a.id]))[a.id]
    ctx.agg.push_history()
    ctx.agg.screen = ctx.agg.screen.model_copy(update={"overlay": "detail", "overlay_ids": [a.id]})
    view = {
        "id": v.short_id, "name": name_of(v), "price": v.price_gbp, "miles": v.mileage, "fuel": v.fuel,
        "gearbox": v.transmission, "power_hp": v.power_hp, "seats": v.seats, "boot_l": v.boot_l,
        "mpg": v.mpg, "ev_range_mi": v.ev_range_mi, "insurance_group": v.insurance_group,
        "ulez": v.ulez_compliant, "colour": v.colour, "status": v.status, "features": v.features,
        "selling_points": v.selling_points,
    }
    view.update(_offer_favourite(ctx, [a.id]))
    return ToolResult(model_view={k: x for k, x in view.items() if x is not None}, ui_actions=[OpenDetail(id=a.id)])


@registry.register(
    "focus_vehicle",
    "Scroll to and highlight a car in the grid while you talk about it. Cheap; use freely.",
    VehicleArgs,
)
async def focus_vehicle(ctx: ToolContext, a: VehicleArgs) -> ToolResult:
    await _require(ctx, [a.id])
    ctx.agg.screen = ctx.agg.screen.model_copy(update={"focused_id": a.id})
    return ToolResult(model_view={"ok": True}, ui_actions=[FocusVehicle(id=a.id)])


# ----------------------------------------------------------------------------- compare
class CompareArgs(_Args):
    ids: list[str] = Field(min_length=2, max_length=3, description="2 or 3 vehicle ids")


@registry.register(
    "compare_vehicles",
    "Open a side-by-side comparison of 2 or 3 cars on screen. Returns which car is best on each row "
    "(price, mileage, economy, boot...). Narrate the key differences; don't read every row.",
    CompareArgs,
)
async def compare_vehicles(ctx: ToolContext, a: CompareArgs) -> ToolResult:
    if len(set(a.ids)) != len(a.ids):
        raise ToolError("Compare needs different cars.")
    found = await _require(ctx, a.ids)
    vehicles = [found[i] for i in a.ids]
    rows, winners = compare(vehicles)
    ctx.agg.push_history()
    ctx.agg.screen = ctx.agg.screen.model_copy(update={"overlay": "compare", "overlay_ids": a.ids})
    return ToolResult(
        model_view={"cars": {v.short_id: name_of(v) for v in vehicles}, "best": winners,
                    "rows": {r.label: r.values for r in rows if r.label in ("Price", "Mileage", "Economy",
                                                                            "EV range", "Boot", "Year")},
                    **_offer_favourite(ctx, a.ids)},
        ui_actions=[OpenCompare(ids=a.ids, rows=rows)],
    )


# ----------------------------------------------------------------------------- gallery
class GalleryArgs(_Args):
    id: str = ID
    tab: Literal["interior", "exterior"] = "interior"


@registry.register(
    "show_gallery",
    "Open the photo gallery for a car on screen, on the interior or exterior tab. Photos are representative "
    "of the model, not the exact car; say so if asked.",
    GalleryArgs,
)
async def show_gallery(ctx: ToolContext, a: GalleryArgs) -> ToolResult:
    v = (await _require(ctx, [a.id]))[a.id]
    imgs = photos_for((await images_for(ctx.db, [v.model_key])).get(v.model_key), v.colour)
    real = [i for i in imgs if i.kind == a.tab and i.source != "placeholder"]
    ctx.agg.push_history()
    ctx.agg.screen = ctx.agg.screen.model_copy(update={"overlay": "gallery", "overlay_ids": [a.id],
                                                       "gallery_tab": a.tab})
    view: dict[str, Any] = {"opened": a.tab, "photos": len(real)}
    if not real:
        view["note"] = f"No {a.tab} photos for this model yet; apologise briefly and offer the other tab."
    return ToolResult(model_view=view, ui_actions=[OpenGallery(id=a.id, tab=a.tab)])


# ----------------------------------------------------------------------------- shortlist / back
@registry.register(
    "shortlist_add",
    "Save a car to the buyer's favourites (shortlist). ONLY when they ask you to save it or say yes to your offer. "
    "\"I like it\" is not a request: ask \"Shall I save it to your favourites?\" first and wait.",
    VehicleArgs,
)
async def shortlist_add(ctx: ToolContext, a: VehicleArgs) -> ToolResult:
    await _require(ctx, [a.id])
    if a.id not in ctx.agg.shortlist:
        if not may_save_car(ctx.buyer_lines[-1] if ctx.buyer_lines else "", ctx.ava_said):
            raise ToolError("NOT saved: the buyer has not asked for it. Do not say it is saved. Ask \"Shall I save it "
                            "to your favourites?\" and wait for their answer.")
        ctx.agg.shortlist.append(a.id)
    return ToolResult({"shortlist": ctx.agg.shortlist}, [ShortlistSet(ids=ctx.agg.shortlist)])


@registry.register("shortlist_remove", "Remove a car from the shortlist.", VehicleArgs)
async def shortlist_remove(ctx: ToolContext, a: VehicleArgs) -> ToolResult:
    ctx.agg.shortlist = [i for i in ctx.agg.shortlist if i != a.id]
    return ToolResult({"shortlist": ctx.agg.shortlist}, [ShortlistSet(ids=ctx.agg.shortlist)])


class NoArgs(_Args):
    pass


@registry.register(
    "close_view",
    "Close whatever is open on screen (comparison, car details, photos, summary, form) and return to the results. "
    "Call it as soon as the buyer turns down what is open, moves on to something else or asks for other cars, "
    "unless you are calling update_search or opening another view in the same turn.",
    NoArgs,
)
async def close_view(ctx: ToolContext, a: NoArgs) -> ToolResult:
    ctx.agg.push_history()
    ctx.agg.screen = ctx.agg.screen.model_copy(update={"overlay": "none", "overlay_ids": [], "gallery_tab": None})
    return ToolResult({"screen": "results"}, [CloseOverlay()])


@registry.register("ui_back", "Go back ONE step to the previous view (e.g. from photos back to the comparison).",
                   NoArgs)
async def ui_back(ctx: ToolContext, a: NoArgs) -> ToolResult:
    ctx.agg.screen = ctx.agg.ui_history.pop() if ctx.agg.ui_history else ScreenState(grid_ids=ctx.agg.last_result_ids)
    return ToolResult({"screen": ctx.agg.screen.overlay}, [Back()])


# ----------------------------------------------------------------------------- buyer profile
CHEAPEST_STOCK_GBP = 6500


class ProfileArgs(_Args):
    name: str | None = Field(None, max_length=60)
    budget_total_max: int | None = Field(None, ge=1000, le=500_000, description="Total budget in GBP")
    budget_monthly_max: int | None = Field(None, ge=50, le=5000, description="Monthly budget in GBP")
    colours_preferred: list[str] | None = Field(None, description="Colours they like")
    colours_avoid: list[str] | None = Field(
        None, description='Colours they dislike or rule out: "no white cars" -> ["white"]')
    body_types: list[Literal["hatchback", "suv", "saloon", "estate", "mpv", "coupe", "convertible"]] | None = None
    fuel: list[Literal["petrol", "diesel", "hybrid", "electric"]] | None = None
    transmission: Literal["manual", "automatic"] | None = None
    seats_min: int | None = Field(None, ge=2, le=9)
    must_haves: list[str] | None = None

    @field_validator("budget_total_max", mode="before")
    @classmethod
    def _coerce_budget(cls, v: object) -> object:
        return coerce_price(v)

    usage_notes: str | None = Field(None, max_length=300, description="Who/what the car is for, in brief")


@registry.register(
    "update_buyer_profile",
    "Save what you learn about the buyer (name, budget, colours they like/avoid, body type, fuel, gearbox, "
    "seats, must-haves, usage). Call it in the SAME turn you learn any of these, before you reply. "
    "Budget/body/fuel/gearbox/seats also "
    "become search filters; liked or avoided colours only re-rank (to SHOW only one colour, use update_search "
    "colours). The screen refreshes by itself.",
    ProfileArgs,
)
async def update_buyer_profile(ctx: ToolContext, a: ProfileArgs) -> ToolResult:
    agg = ctx.agg
    changes = a.model_dump(exclude_none=True)
    unheard = a.name is not None and not name_given(a.name, ctx.buyer_lines, ctx.ava_said, agg.profile.name)
    if unheard:
        del changes["name"]
    old = agg.profile.model_dump()
    agg.profile = agg.profile.model_copy(update=changes)
    policy = agg.tenant.get("policies", {}).get("finance_example", {})

    delta: dict[str, Any] = {}
    if a.budget_total_max:
        delta["price_max"] = a.budget_total_max
    elif a.budget_monthly_max and policy:
        delta["price_max"] = finance.max_price_for_monthly(a.budget_monthly_max, policy)
    if a.body_types:
        delta["body_types"] = a.body_types
    if a.fuel:
        delta["fuel"] = a.fuel
    if a.transmission:
        delta["transmission"] = a.transmission
    if a.seats_min:
        delta["seats_min"] = a.seats_min
    before = agg.search
    if a.colours_preferred is not None or a.colours_avoid is not None:
        agg.search = agg.search.model_copy(update={"prefs": agg.search.prefs.model_copy(update={
            "colours_preferred": agg.profile.colours_preferred, "colours_avoid": agg.profile.colours_avoid})})
    change = SearchDelta(set=Filters.model_validate(delta) if delta else None)
    ui_actions: list[Any] = []
    if agg.search.apply(change) != before:  # what changes the search changes the screen
        done = await apply_search(ctx.db, agg, change, ctx.metered, semantic_enabled=ctx.semantic_enabled,
                                  close_overlay=True)
        ui_actions = [done.action]

    view: dict[str, Any] = {"saved": list(changes), "search_filters_now": _labels(agg.search)}
    if unheard:
        keep = f"Their name is still {agg.profile.name}." if agg.profile.name else "You do not know their name."
        view["name_note"] = f"Name NOT saved: the buyer did not give it. {keep} Never guess; ask only if it matters."
    if ui_actions:
        view["total"] = agg.last_total
    if a.budget_monthly_max and "price_max" in delta:
        view["monthly_note"] = (f"£{a.budget_monthly_max}/month ≈ £{delta['price_max']:,} cash price on our "
                                f"illustrative {policy.get('apr_percent')}% APR, {policy.get('term_months')}-month "
                                "example. Mention it's illustrative.")
    if a.budget_total_max is not None and a.budget_total_max < 5000:
        view["note"] = "Budget is below our cheapest stock (~£6,500). Gently check the figure."
    return ToolResult(
        model_view=view,
        ui_actions=ui_actions,
        events=[{"kind": "profile_update", "field": k, "old": old.get(k), "new": v} for k, v in changes.items()],
    )


# ----------------------------------------------------------------------------- select / handoff / unmet
@registry.register(
    "select_vehicle",
    "The user has chosen a car ('I'll take this one'). Opens a summary with an illustrative finance example "
    "and next steps (reserve/callback). Do not promise discounts or availability beyond what's shown.",
    VehicleArgs,
)
async def select_vehicle(ctx: ToolContext, a: VehicleArgs) -> ToolResult:
    v = (await _require(ctx, [a.id]))[a.id]
    if v.status != "available":
        raise ToolError(f"{a.id} is {v.status}. Offer similar cars instead.")
    policy = ctx.agg.tenant.get("policies", {})
    fin = finance.example(v.price_gbp, policy.get("finance_example", {}))
    ctx.agg.push_history()
    ctx.agg.screen = ctx.agg.screen.model_copy(update={"overlay": "selection", "overlay_ids": [a.id]})
    return ToolResult(
        model_view={"selected": name_of(v), "price": v.price_gbp,
                    "finance_example": {"monthly": fin.monthly_gbp, "deposit": fin.deposit_gbp,
                                        "term_months": fin.term_months, "apr": fin.apr_percent},
                    "next_step": policy.get("reservation", ""), "say": "It's an illustrative example, not a quote."},
        ui_actions=[OpenSelection(id=a.id, finance=fin)],
        events=[{"kind": "vehicle_selected", "vehicle_id": a.id}],
    )


class HandoffArgs(_Args):
    reason: str = Field(max_length=200)
    vehicle_id: str | None = Field(None, pattern=r"^V\d{3}$")


@registry.register(
    "request_human_handoff",
    "Open a callback form so a human from the dealership contacts the user. CALL THIS IMMEDIATELY (do not ask "
    "first) when they ask to speak to a person, book a test drive, get a part-exchange valuation, or want "
    "anything you can't do yourself. Then tell them to fill in the short form.",
    HandoffArgs,
)
async def request_human_handoff(ctx: ToolContext, a: HandoffArgs) -> ToolResult:
    ctx.agg.push_history()
    ctx.agg.screen = ctx.agg.screen.model_copy(update={"overlay": "handoff"})
    return ToolResult(model_view={"opened": "callback form", "say": "Ask them to fill in the short form."},
                      ui_actions=[OpenHandoffForm(reason=a.reason, vehicle_id=a.vehicle_id)],
                      events=[{"kind": "handoff_requested", "reason": a.reason}])


class UnmetArgs(_Args):
    kind: Literal["unknown_entity", "unsupported_question", "no_match"]
    summary: str = Field(max_length=200, description="What they wanted, in a few words")


@registry.register(
    "log_unmet_request",
    "Record something the user wanted that we don't stock or can't answer (e.g. a model we don't have, "
    "a feature not in our data). Call it, then continue helping.",
    UnmetArgs,
)
async def log_unmet_request(ctx: ToolContext, a: UnmetArgs) -> ToolResult:
    return ToolResult(model_view={"logged": True},
                      events=[{"kind": "demand_gap", "raw_text": a.summary, "filters": {}, "gap_kind": a.kind}])
