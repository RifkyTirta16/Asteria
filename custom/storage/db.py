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
import ssl
from typing import Any, AsyncGenerator, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import NullPool

DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./custom/asteria_storage.db"
_ASYNCPG_STRIP_QUERY_KEYS = frozenset({"sslmode", "channel_binding", "gssencmode", "target_session_attrs"})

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


def _prepare_async_engine_args(url: str) -> tuple[str, dict[str, Any]]:
    """Build SQLAlchemy async engine URL & kwargs safe for SQLite, Neon & PgBouncer."""
    normalized = _normalize_database_url(url)
    if normalized.startswith("sqlite+aiosqlite://"):
        return normalized, {
            "connect_args": {"check_same_thread": False},
            "pool_pre_ping": True,
        }

    if not normalized.startswith("postgresql+asyncpg://"):
        return normalized, {"pool_pre_ping": True}

    parts = urlsplit(normalized)
    raw_params = parse_qsl(parts.query, keep_blank_values=True)
    sslmode: Optional[str] = None
    kept_params: list[tuple[str, str]] = []
    for k, v in raw_params:
        kl = k.lower()
        if kl == "sslmode":
            sslmode = v.lower()
            continue
        if kl in _ASYNCPG_STRIP_QUERY_KEYS:
            continue
        kept_params.append((k, v))

    clean_url = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(kept_params), parts.fragment)
    )
    host = (parts.hostname or "").lower()
    connect_args: dict[str, Any] = {}

    needs_ssl = (
        (sslmode is not None and sslmode != "disable")
        or host.endswith(".neon.tech")
        or host.endswith(".supabase.co")
    )
    if needs_ssl:
        connect_args["ssl"] = ssl.create_default_context()

    is_pooled = "-pooler." in host or bool(os.getenv("VERCEL"))
    if is_pooled:
        # Required for PgBouncer / Neon transaction pooling to avoid prepared statement collisions.
        connect_args["statement_cache_size"] = 0

    engine_kwargs: dict[str, Any] = {
        "connect_args": connect_args,
        "pool_pre_ping": True,
    }
    if os.getenv("VERCEL"):
        engine_kwargs["poolclass"] = NullPool
    return clean_url, engine_kwargs


def _default_database_url() -> str:
    if os.getenv("VERCEL"):
        return "sqlite+aiosqlite:////tmp/asteria_storage.db"
    return DEFAULT_DATABASE_URL


def get_database_url() -> str:
    raw = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or _default_database_url()
    return _normalize_database_url(raw)


def get_engine(url: Optional[str] = None, echo: bool = False):
    """Mengembalikan async engine (dikosongkan per pemanggilan untuk uji isolasi)."""
    global _engine, _engine_url, _session_factory
    raw_url = url or os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or _default_database_url()
    normalized_url = _normalize_database_url(raw_url)
    clean_url, engine_kwargs = _prepare_async_engine_args(normalized_url)
    engine = create_async_engine(clean_url, echo=echo, **engine_kwargs)
    _session_factory = async_sessionmaker(engine, expire_on_commit=False)
    _engine = engine
    _engine_url = normalized_url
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
