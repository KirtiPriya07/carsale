"""Async engine/session factory (SQLite file + sqlite-vec)."""

from __future__ import annotations

from typing import Any

import sqlite_vec
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()
engine = create_async_engine(_settings.database_url,
                             connect_args={"timeout": _settings.db_busy_timeout_ms / 1000})


@event.listens_for(engine.sync_engine, "connect")
def _configure(connection: Any, _: Any) -> None:
    connection.run_async(lambda c: c.enable_load_extension(True))
    connection.run_async(lambda c: c.load_extension(sqlite_vec.loadable_path()))
    connection.run_async(lambda c: c.enable_load_extension(False))
    cursor = connection.cursor()
    for pragma in ("journal_mode=WAL", "synchronous=NORMAL", "foreign_keys=ON"):  # WAL: readers never block
        cursor.execute(f"PRAGMA {pragma}")
    cursor.close()


SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
