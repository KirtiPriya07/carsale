"""Async engine/session factory."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()
engine = create_async_engine(
    _settings.database_url, pool_pre_ping=True, pool_size=10, max_overflow=5, pool_timeout=5,
    connect_args={"server_settings": {"statement_timeout": str(_settings.db_statement_timeout_ms)}})
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
