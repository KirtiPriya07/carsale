"""Vehicle reads shared by tools and REST. Tenant-scoped on every query (ADR-0025)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Vehicle, VehicleImage
from app.protocol.ui import VehicleCard

PLACEHOLDER = "/placeholders/exterior.svg"


async def get_by_short_ids(db: AsyncSession, tenant_id: uuid.UUID, ids: list[str]) -> dict[str, Vehicle]:
    if not ids:
        return {}
    rows = (await db.execute(
        select(Vehicle).where(Vehicle.tenant_id == tenant_id, Vehicle.short_id.in_(ids))
    )).scalars().all()
    return {v.short_id: v for v in rows}


async def images_for(db: AsyncSession, model_keys: list[str]) -> dict[str, list[VehicleImage]]:
    if not model_keys:
        return {}
    rows = (await db.execute(
        select(VehicleImage).where(VehicleImage.model_key.in_(set(model_keys)))
        .order_by(VehicleImage.model_key, VehicleImage.kind, VehicleImage.position)
    )).scalars().all()
    out: dict[str, list[VehicleImage]] = {}
    for r in rows:
        out.setdefault(r.model_key, []).append(r)
    return out


def photos_for(imgs: list[VehicleImage] | None, colour: str) -> list[VehicleImage]:
    """Photos are per model: never show an exterior in a different colour from the car being described."""
    return [i for i in imgs or [] if i.kind != "exterior" or i.colour == colour]


def hero_image(imgs: list[VehicleImage] | None, colour: str) -> str:
    for i in photos_for(imgs, colour):
        if i.kind == "exterior":
            return i.url
    return PLACEHOLDER


def card_from_row(row: dict[str, Any], image: str, reasons: list[str] | None = None) -> VehicleCard:
    return VehicleCard(
        id=row["short_id"], make=row["make"], model=row["model"], variant=row["variant"], year=row["year"],
        price_gbp=row["price_gbp"], mileage=row["mileage"], fuel=row["fuel"], transmission=row["transmission"],
        body_type=row["body_type"], colour=row["colour"], seats=row["seats"], image=image,
        status=row.get("status", "available"), reasons=reasons or [],
    )


def card_from_vehicle(v: Vehicle, image: str) -> VehicleCard:
    return card_from_row({c.name: getattr(v, c.name) for c in Vehicle.__table__.columns}, image)


def name_of(row: dict[str, Any] | Vehicle) -> str:
    g = row.get if isinstance(row, dict) else (lambda k: getattr(row, k))
    return f"{g('year')} {g('make')} {g('model')} {g('variant')}"
