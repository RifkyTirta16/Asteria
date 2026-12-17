"""Database engine & session factory (Fase 6).

Dua backend didukung dengan antarmuka async yang sama:
- SQLite (`aiosqlite`) — dev lokal, CLI, dan unit test cepat.
- PostgreSQL (`asyncpg` + SQLAlchemy 2.0 async) — produksi multi-tenant.

Semua sesi mengembalikan `AsyncSession`. Untuk uji isolasi multi-tenant gunakan SQLite
dengan `check_same_thread=False` dan `DATABASE_URL=sqlite+aiosqlite:///:memory:`
atau file. Untuk produksi set `DATABASE_URL=postgresql+asyncpg://...`.
"""

from __future__ import annotations

import os
from typing import AsyncGenerator, Optional

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import declarative_base

DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./custom/asteria_storage.db"

Base = declarative_base()

_engine: Optional[object] = None
_engine_url: Optional[str] = None
_session_factory: Optional[async_sessionmaker[AsyncSession]] = None


def _normalize_database_url(url: str) -> str:
    """PostgreSQL `postgres://` -> `postgresql+asyncpg://`; keep SQLite as-is."""
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+asyncpg://", 1)
    elif url.startswith("postgresql://") and "+asyncpg" not in url:
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


def _default_database_url() -> str:
    if os.getenv("VERCEL"):
        return "sqlite+aiosqlite:////tmp/asteria_storage.db"
    return DEFAULT_DATABASE_URL


def get_database_url() -> str:
    return _normalize_database_url(os.getenv("DATABASE_URL") or _default_database_url())


def get_engine(url: Optional[str] = None, echo: bool = False):
    """Mengembalikan async engine (dikosongkan per pemanggilan untuk uji isolasi)."""
    global _engine, _engine_url, _session_factory
    database_url = _normalize_database_url(url or os.getenv("DATABASE_URL") or _default_database_url())
    connect_args: dict = {}
    if database_url.startswith("sqlite+aiosqlite://"):
        connect_args = {"check_same_thread": False}
    engine = create_async_engine(database_url, echo=echo, connect_args=connect_args, pool_pre_ping=True)
    _session_factory = async_sessionmaker(engine, expire_on_commit=False)
    _engine = engine
    _engine_url = database_url
    return engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    current_url = get_database_url()
    if _session_factory is None or _engine_url != current_url:
        get_engine(current_url)
    assert _session_factory is not None
    return _session_factory


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency-style async session."""
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def dispose_engine() -> None:
    global _engine, _engine_url, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _engine_url = None
        _session_factory = None


async def create_all(url: Optional[str] = None) -> None:
    """Buat seluruh tabel (untuk uji / bootstrap dev; produksi pakai Alembic)."""
    target_url = _normalize_database_url(url) if url is not None else get_database_url()
    engine = _engine if (_engine is not None and _engine_url == target_url) else get_engine(target_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


__all__ = [
    "Base",
    "get_database_url",
    "get_engine",
    "get_session_factory",
    "get_session",
    "dispose_engine",
    "create_all",
    "DEFAULT_DATABASE_URL",
]
