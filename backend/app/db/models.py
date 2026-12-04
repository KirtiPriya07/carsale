"""ORM models. Schema rationale: docs/DESIGN.md §4. Every tenant-scoped table carries tenant_id (ADR-0025)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from app.db.base import Base

EMBED_DIM = 1024


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Tenant(Base, TimestampMixin):
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Vehicle(Base, TimestampMixin):
    __tablename__ = "vehicles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "short_id"),
        Index("ix_vehicles_search", "tenant_id", "status", "category", "price_gbp"),
        # Declared here so autogenerate knows it (a hand-written index was once "detected as removed").
        Index(
            "ix_vehicles_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    short_id: Mapped[str] = mapped_column(String(8))  # V001..V200 (ADR-0018)
    model_key: Mapped[str] = mapped_column(String(80), index=True)  # e.g. "ford-focus" -> shared images
    make: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(60))
    variant: Mapped[str] = mapped_column(String(120))
    year: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(30))
    body_type: Mapped[str] = mapped_column(String(30))
    fuel: Mapped[str] = mapped_column(String(20))
    transmission: Mapped[str] = mapped_column(String(20))
    engine_l: Mapped[float | None] = mapped_column(Float)
    power_hp: Mapped[int] = mapped_column(Integer)
    mileage: Mapped[int] = mapped_column(Integer)
    price_gbp: Mapped[int] = mapped_column(Integer)
    colour: Mapped[str] = mapped_column(String(30))
    doors: Mapped[int] = mapped_column(Integer)
    seats: Mapped[int] = mapped_column(Integer)
    boot_l: Mapped[int] = mapped_column(Integer)
    mpg: Mapped[float | None] = mapped_column(Float)
    ev_range_mi: Mapped[int | None] = mapped_column(Integer)
    co2_gkm: Mapped[int] = mapped_column(Integer)
    insurance_group: Mapped[int] = mapped_column(Integer)
    ulez_compliant: Mapped[bool] = mapped_column(Boolean)
    features: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    description: Mapped[str] = mapped_column(Text, default="")
    selling_points: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    ideal_for: Mapped[list[str]] = mapped_column(ARRAY(String), default=list, server_default="{}")
    status: Mapped[str] = mapped_column(String(12), default="available")  # available|reserved|sold
    search_text: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class VehicleImage(Base, TimestampMixin):
    __tablename__ = "vehicle_images"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_key: Mapped[str] = mapped_column(String(80), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # exterior|interior
    colour: Mapped[str | None] = mapped_column(String(20))  # body colour of an exterior photo
    url: Mapped[str] = mapped_column(Text)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(30))  # commons|unsplash|pexels|placeholder
    author: Mapped[str | None] = mapped_column(String(200))
    licence: Mapped[str | None] = mapped_column(String(80))
    attribution_url: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, default=0)


class Session(Base, TimestampMixin):
    __tablename__ = "sessions"
    __table_args__ = (Index("ix_sessions_status_lease", "status", "lease_until"),)  # reaper + concurrency cap
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    visitor_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|interrupted|ended
    mode: Mapped[str] = mapped_column(String(8), default="voice")  # voice|text
    call_id: Mapped[str | None] = mapped_column(String(120))
    resumed_from: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    prompt_version: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(60))
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    strikes: Mapped[int] = mapped_column(Integer, default=0)
    token_totals: Mapped[dict[str, int]] = mapped_column(JSONB, default=dict)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 5), default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_reason: Mapped[str | None] = mapped_column(String(30))
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    if TYPE_CHECKING:  # mapped below, once BuyerProfile exists
        buyer_name: Mapped[str | None]


class SessionState(Base):
    """Durable session aggregate (ADR-0019). Rebuilt into memory on resume/reconnect."""

    __tablename__ = "session_state"
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), primary_key=True)
    search_state: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    screen_state: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    shortlist: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    last_seq: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class BuyerProfile(Base):
    __tablename__ = "buyer_profiles"
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(80))
    budget_total_max: Mapped[int | None] = mapped_column(Integer)
    budget_monthly_max: Mapped[int | None] = mapped_column(Integer)
    colours_preferred: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    colours_avoid: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    body_types: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    fuel: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    transmission: Mapped[str | None] = mapped_column(String(20))
    seats_min: Mapped[int | None] = mapped_column(Integer)
    must_haves: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    usage_notes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


# Read-only: lets session lists show who the buyer is without a second query.
Session.buyer_name = column_property(
    select(BuyerProfile.name).where(BuyerProfile.session_id == Session.id).correlate_except(BuyerProfile)
    .scalar_subquery()
)


class SessionEvent(Base, TimestampMixin):
    """Append-only event log. The transcript is a view over this table (ADR-0024)."""

    __tablename__ = "session_events"
    __table_args__ = (Index("ix_session_events_session_seq", "session_id", "seq", unique=True),
                      Index("ix_session_events_session_kind", "session_id", "kind"))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"))
    seq: Mapped[int] = mapped_column(Integer)  # assigned inside the insert (persistence.append_event)
    position: Mapped[int] = mapped_column(BigInteger)  # microseconds: when this entered the conversation
    item_id: Mapped[str | None] = mapped_column(String(80))  # Realtime conversation item, if any
    previous_item_id: Mapped[str | None] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True)


class UsageEvent(Base, TimestampMixin):
    __tablename__ = "usage_events"
    __table_args__ = (Index("ix_usage_events_created", "created_at"),)  # today's spend, on every new session
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id"), index=True)
    provider: Mapped[str] = mapped_column(String(20))  # openai|mistral
    model: Mapped[str] = mapped_column(String(60))
    purpose: Mapped[str] = mapped_column(String(30))  # realtime|embed|datagen|judge|guard|summary|text
    response_id: Mapped[str] = mapped_column(String(120), unique=True)  # idempotency key
    input_text: Mapped[int] = mapped_column(Integer, default=0)
    input_audio: Mapped[int] = mapped_column(Integer, default=0)
    input_cached: Mapped[int] = mapped_column(Integer, default=0)
    output_text: Mapped[int] = mapped_column(Integer, default=0)
    output_audio: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 6), default=0)
    trusted: Mapped[bool] = mapped_column(Boolean, default=True)


class DemandGap(Base, TimestampMixin):
    __tablename__ = "demand_gaps"
    __table_args__ = (UniqueConstraint("tenant_id", "normalized_key"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    normalized_key: Mapped[str] = mapped_column(String(300))
    raw_text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30))
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    count: Mapped[int] = mapped_column(Integer, default=1)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    session_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    status: Mapped[str] = mapped_column(String(12), default="new")  # new|reviewed|actioned


class SecurityEvent(Base, TimestampMixin):
    __tablename__ = "security_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    excerpt: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(30))
    strike: Mapped[int] = mapped_column(Integer)


class Lead(Base, TimestampMixin):
    __tablename__ = "leads"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), index=True)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vehicles.id"))
    kind: Mapped[str] = mapped_column(String(12))  # reserve|callback|handoff
    name: Mapped[str | None] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(30))
    preferred_time: Mapped[str | None] = mapped_column(String(60))
    summary: Mapped[str] = mapped_column(Text, default="")
    consent: Mapped[bool] = mapped_column(Boolean, default=False)
    vehicle: Mapped[Vehicle | None] = relationship(lazy="joined", viewonly=True)
