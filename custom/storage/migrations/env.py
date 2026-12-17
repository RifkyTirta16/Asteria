"""Alembic environment untuk `custom.storage` (Fase 6).

Target metadata adalah `custom.storage.db.Base.metadata`. DATABASE_URL diambil dari
env atau `alembic.ini`; untuk uji gunakan `-x` atau set `DATABASE_URL`.
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from custom.storage.db import Base, _normalize_database_url, _prepare_async_engine_args  # noqa: F401
import custom.storage.models  # noqa: F401  (populate Base.metadata)

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    raw = (
        os.getenv("DATABASE_URL_UNPOOLED")
        or os.getenv("POSTGRES_URL_NON_POOLING")
        or os.getenv("DATABASE_URL")
        or os.getenv("POSTGRES_URL")
        or config.get_main_option("sqlalchemy.url")
        or ""
    )
    return _normalize_database_url(raw)


def run_migrations_offline() -> None:
    url, _ = _prepare_async_engine_args(get_url())
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    clean_url, engine_kwargs = _prepare_async_engine_args(get_url())
    connectable = create_async_engine(clean_url, **engine_kwargs)
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
