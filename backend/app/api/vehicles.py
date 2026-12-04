"""Public catalogue endpoints: manual browsing works with no AI at all (voice is an accelerator, not a gate)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from app.db.base import SessionLocal
from app.db.models import Vehicle
from app.domain.search import Filters, SearchState
from app.guard.limits import limiter
from app.protocol.ui import VehicleCard
from app.realtime.session_service import tenant_id
from app.repo.vehicles import card_from_row, get_by_short_ids, hero_image, images_for, photos_for
from app.retrieval.service import search
from app.usage.metered import get_metered

router = APIRouter(prefix="/api/vehicles", tags=["catalogue"])


class ImageOut(BaseModel):
    kind: str
    url: str
    source: str
    author: str | None = None
    licence: str | None = None
    attribution_url: str | None = None
    representative: bool = True


class CatalogOut(BaseModel):
    total: int
    vehicles: list[VehicleCard]
    degraded: bool


class FacetsOut(BaseModel):
    makes: list[str]


class VehicleDetailOut(BaseModel):
    short_id: str
    model_key: str
    make: str
    model: str
    variant: str
    year: int
    category: str
    body_type: str
    fuel: str
    transmission: str
    engine_l: float | None
    power_hp: int
    mileage: int
    price_gbp: int
    colour: str
    doors: int
    seats: int
    boot_l: int
    mpg: float | None
    ev_range_mi: int | None
    co2_gkm: int
    insurance_group: int
    ulez_compliant: bool
    features: list[str]
    description: str
    selling_points: list[str]
    ideal_for: list[str]
    status: str
    images: list[ImageOut]


@router.get("", response_model=CatalogOut)
@limiter.limit("90/minute")  # a free-text query costs an embedding
async def list_vehicles(
    request: Request,
    price_max: Annotated[int | None, Query(ge=1000, le=500_000)] = None,
    price_min: Annotated[int | None, Query(ge=0, le=500_000)] = None,
    categories: Annotated[list[str] | None, Query()] = None,
    body_types: Annotated[list[str] | None, Query()] = None,
    fuel: Annotated[list[str] | None, Query()] = None,
    transmission: str | None = None,
    colours: Annotated[list[str] | None, Query()] = None,
    seats_min: Annotated[int | None, Query(ge=2, le=9)] = None,
    year_min: Annotated[int | None, Query(ge=2010, le=2030)] = None,
    mileage_max: Annotated[int | None, Query(ge=1000, le=200_000)] = None,
    makes: Annotated[list[str] | None, Query()] = None,
    ulez_only: bool = False,
    query: Annotated[str | None, Query(max_length=200)] = None,
    sort: str = "relevance",
    limit: Annotated[int, Query(ge=1, le=60)] = 24,
) -> CatalogOut:
    # parameter names are the filter model's field names, so the browser sends its filter state as it is
    raw = {"price_max": price_max, "price_min": price_min, "categories": categories, "body_types": body_types,
           "fuel": fuel, "transmission": transmission, "colours": colours, "seats_min": seats_min, "year_min": year_min,
           "mileage_max": mileage_max, "makes": makes, "ulez_only": ulez_only}
    try:
        state = SearchState(filters=Filters.model_validate({k: v for k, v in raw.items() if v not in (None, [])}),
                            query=query, sort=sort)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False)) from e
    async with SessionLocal() as db:
        res = await search(db, await tenant_id(), state, get_metered(), max_relax_steps=0)
        top = res.ranked[:limit]
        imgs = await images_for(db, [c.row["model_key"] for c in top])
    cards = [card_from_row(c.row, hero_image(imgs.get(c.row["model_key"]), c.row["colour"])) for c in top]
    return CatalogOut(total=res.total, vehicles=cards, degraded=res.degraded)


@router.get("/facets", response_model=FacetsOut)
async def facets() -> FacetsOut:
    """Choices for filter controls whose options depend on stock."""
    async with SessionLocal() as db:
        makes = await db.scalars(select(Vehicle.make).where(
            Vehicle.tenant_id == await tenant_id(), Vehicle.status != "sold").distinct().order_by(Vehicle.make))
        return FacetsOut(makes=list(makes))


@router.get("/{short_id}", response_model=VehicleDetailOut)
async def get_vehicle(short_id: str) -> VehicleDetailOut:
    async with SessionLocal() as db:
        found = await get_by_short_ids(db, await tenant_id(), [short_id])
        v = found.get(short_id)
        if v is None:
            raise HTTPException(404, "vehicle not found")
        imgs = photos_for((await images_for(db, [v.model_key])).get(v.model_key), v.colour)
    return VehicleDetailOut(
        **{k: getattr(v, k) for k in VehicleDetailOut.model_fields if k != "images"},
        images=[ImageOut(kind=i.kind, url=i.url, source=i.source, author=i.author, licence=i.licence,
                         attribution_url=i.attribution_url) for i in imgs])
