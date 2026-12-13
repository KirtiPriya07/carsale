"""Canonical SearchState, owned by the server (ADR-0014). The LLM only sends deltas (set/unset).

Hard filters are exact (SQL). A colour the buyer asks to see is a hard filter; colours they merely like or avoid are
SOFT preferences (re-rank only, ASSUMPTIONS A14).
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Category = Literal["hatchback", "suv", "saloon", "estate", "mpv", "coupe_convertible", "ev", "hybrid", "sports_luxury"]
BodyType = Literal["hatchback", "suv", "saloon", "estate", "mpv", "coupe", "convertible"]
Fuel = Literal["petrol", "diesel", "hybrid", "electric"]
Transmission = Literal["manual", "automatic"]
Colour = Literal["black", "white", "grey", "silver", "blue", "red", "green", "yellow", "orange", "brown"]
_FINISHES = ("matt ", "matte ", "metallic ", "gloss ", "glossy ", "pearl ")  # not recorded in stock data
Sort = Literal["relevance", "price_asc", "price_desc", "mileage_asc", "year_desc"]

# Order in which hard filters are relaxed when nothing matches (PLAN: fallback ladder).
RELAXATION_ORDER: tuple[str, ...] = (
    "mileage_max", "year_min", "price_min", "price_max", "colours", "makes", "body_types")

PRICE_CAP = 500_000
_CATEGORY_MEANS: dict[str, tuple[tuple[str, ...], str | None]] = {
    "hatchback": (("hatchback",), None), "suv": (("suv",), None), "saloon": (("saloon",), None),
    "estate": (("estate",), None), "mpv": (("mpv",), None), "coupe_convertible": (("coupe", "convertible"), None),
    "ev": ((), "electric"), "hybrid": ((), "hybrid"),
}
_PRICE_RE = re.compile(r"^\s*£?\s*([\d,]*\.?\d+)\s*(k|grand|m|million)?\s*$", re.IGNORECASE)


def coerce_price(v: object) -> object:
    """Be liberal in what we accept: 20, "20k", "£20,000", "twenty grand" digits -> whole GBP.
    1-999 is read as thousands ("under 20" = 20000). Out-of-range values clamp instead of failing the turn."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, str):
        m = _PRICE_RE.match(v)
        if not m:
            return v
        num = float(m.group(1).replace(",", ""))
        unit = (m.group(2) or "").lower()
        num *= 1_000_000 if unit in ("m", "million") else 1000 if unit in ("k", "grand") else 1
        v = num
    if isinstance(v, (int, float)):
        n = float(v)
        if 0 < n < 1000:
            n *= 1000
        return int(min(max(n, 0), PRICE_CAP))
    return v


class Filters(BaseModel):
    # sent to the browser as the filter controls' state, so defaults are always present on the wire
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)

    price_max: int | None = Field(None, ge=1000, le=PRICE_CAP, description="Max price in GBP (whole pounds)")
    price_min: int | None = Field(None, ge=0, le=PRICE_CAP, description="Min price in GBP (whole pounds)")
    categories: list[Category] = Field(default_factory=list)
    body_types: list[BodyType] = Field(default_factory=list)
    fuel: list[Fuel] = Field(default_factory=list)
    transmission: Transmission | None = None
    colours: list[Colour] = Field(default_factory=list, description="Only show cars in these colours")
    seats_min: int | None = Field(None, ge=2, le=9)
    year_min: int | None = Field(None, ge=2010, le=2030)
    mileage_max: int | None = Field(None, ge=1000, le=200_000)
    makes: list[str] = Field(default_factory=list, max_length=6)
    ulez_only: bool = False

    @field_validator("price_min", "price_max", mode="before")
    @classmethod
    def _coerce_price(cls, v: object) -> object:
        return coerce_price(v)

    @field_validator("transmission", "fuel", "body_types", "categories", mode="before")
    @classmethod
    def _lower_enums(cls, v: object) -> object:
        """Models send "Automatic" / ["Petrol"]. Be liberal in what we accept, strict in what we do (found in the admin
        transcript: a capitalised enum failed a whole voice turn)."""
        if isinstance(v, str):
            return v.strip().lower()
        if isinstance(v, list):
            return [x.strip().lower() if isinstance(x, str) else x for x in v]
        return v

    @field_validator("colours", mode="before")
    @classmethod
    def _plain_colours(cls, v: object) -> object:
        """"Matt Black" or "gray" mean the stock colour: finishes are not recorded, so they are dropped."""
        if not isinstance(v, (str, list)):
            return v
        out: list[object] = []
        for c in [v] if isinstance(v, str) else v:
            if isinstance(c, str):
                c = c.strip().lower()
                for finish in _FINISHES:
                    c = c.removeprefix(finish)
                c = "grey" if c == "gray" else c
            if c not in out:
                out.append(c)
        return out

    @model_validator(mode="after")
    def _categories_are_not_body_styles(self) -> Filters:
        """A stock category is one bucket per car (an electric SUV is filed under "ev"), so filtering on category
        "suv" silently loses cars. Models confuse the two (found by the voice eval): ask by body style or fuel."""
        kept: list[str] = []
        for c in self.categories:
            bodies, fuel = _CATEGORY_MEANS.get(c, ((), None))
            self.body_types += [b for b in bodies if b not in self.body_types]  # type: ignore[misc]
            if fuel and fuel not in self.fuel:
                self.fuel.append(fuel)  # type: ignore[arg-type]
            if not bodies and not fuel:
                kept.append(c)
        self.categories = kept  # type: ignore[assignment]
        return self

    @field_validator("makes")
    @classmethod
    def _norm_makes(cls, v: list[str]) -> list[str]:
        return [m.strip().title() for m in v if m.strip()][:6]


class Preferences(BaseModel):
    """Soft signals: re-rank, never exclude."""

    model_config = ConfigDict(extra="forbid")

    colours_preferred: list[str] = Field(default_factory=list, max_length=5)
    colours_avoid: list[str] = Field(default_factory=list, max_length=5)


class SearchDelta(BaseModel):
    """One change to the search. The assistant (update_search) and the buyer's filter controls send the same thing."""

    model_config = ConfigDict(extra="forbid")

    set: Filters | None = Field(None, description="Filters to add or change. Omitted filters are kept.")
    unset: list[str] = Field(default_factory=list, description="Filter names to remove, e.g. ['price_max']")
    query: str | None = Field(None, max_length=200,
                              description="Lifestyle/intent words for semantic ranking, e.g. 'room for a big dog'")
    clear_query: bool = False
    sort: Sort | None = None
    clear_all: bool = Field(False, description=(
        "Start over: remove EVERY filter, search wording, colour preference and sort, then apply 'set'. "
        "Use when they ask to reset, clear or remove everything, or to start again."))


class SearchState(BaseModel):
    filters: Filters = Field(default_factory=Filters)
    prefs: Preferences = Field(default_factory=Preferences)
    query: str | None = Field(None, max_length=200, description="Free-text intent for semantic ranking")
    sort: Sort = "relevance"

    def apply(self, d: SearchDelta) -> SearchState:
        return self.apply_delta(set_=d.set.model_dump(exclude_unset=True) if d.set else None, unset=d.unset,
                                query=d.query, clear_query=d.clear_query, sort=d.sort,
                                clear_all=d.clear_all)

    def apply_delta(
        self,
        set_: dict[str, object] | None = None,
        unset: list[str] | None = None,
        query: str | None = None,
        clear_query: bool = False,
        sort: Sort | None = None,
        clear_all: bool = False,
    ) -> SearchState:
        """Return a NEW state. Unknown keys raise (pydantic extra=forbid) -> validation error to the model."""
        base = SearchState() if clear_all else self
        data = base.filters.model_dump()
        for key in unset or []:
            if key not in Filters.model_fields:
                raise ValueError(f"unknown filter '{key}'")
            data[key] = Filters.model_fields[key].get_default(call_default_factory=True)
        data.update(set_ or {})
        new_query = None if clear_query else (query.strip() if query else base.query)
        return SearchState(
            filters=Filters.model_validate(data),
            prefs=base.prefs,
            query=new_query or None,
            sort=sort or base.sort,
        )

    def active_chips(self) -> list[dict[str, str]]:
        """Human-readable filter labels for the model, captions and notes. The screen shows the controls."""
        f = self.filters
        chips: list[dict[str, str]] = []
        if f.price_max:
            chips.append({"key": "price_max", "label": f"Under £{f.price_max:,}"})
        if f.price_min:
            chips.append({"key": "price_min", "label": f"Over £{f.price_min:,}"})
        for c in f.categories:
            chips.append({"key": "categories", "label": c.replace("_", " / ").title()})
        for b in f.body_types:
            chips.append({"key": "body_types", "label": b.title()})
        for fu in f.fuel:
            chips.append({"key": "fuel", "label": fu.title()})
        if f.transmission:
            chips.append({"key": "transmission", "label": f.transmission.title()})
        for col in f.colours:
            chips.append({"key": "colours", "label": col.title()})
        if f.seats_min:
            chips.append({"key": "seats_min", "label": f"{f.seats_min}+ seats"})
        if f.year_min:
            chips.append({"key": "year_min", "label": f"{f.year_min} or newer"})
        if f.mileage_max:
            chips.append({"key": "mileage_max", "label": f"Under {f.mileage_max:,} miles"})
        for m in f.makes:
            chips.append({"key": "makes", "label": m})
        if f.ulez_only:
            chips.append({"key": "ulez_only", "label": "ULEZ compliant"})
        if self.query:
            chips.append({"key": "query", "label": f"“{self.query}”"})
        return chips
