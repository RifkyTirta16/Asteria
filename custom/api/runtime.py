"""Application lifespan, WebSocket fan-out and health endpoints."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from typing import Any, Optional

import redis.asyncio as aioredis
from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect
from sqlalchemy import inspect, text

from custom.api.deps import DBSession
from custom.api.security import rate_limiter
from custom.api.services.market_data import latest_markets
from custom.api.services.serverless import IS_VERCEL
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.logging import get_logger
from custom.storage.db import create_all as db_create_all
from custom.storage.db import Base, get_database_url, get_session_factory
from custom.storage.repos.backtests import BacktestJobRepository
from custom.workers.market_ingestor import REDIS_CHANNEL

logger = get_logger(__name__)

router = APIRouter()


_websocket_clients: set[WebSocket] = set()
_redis_client: Optional[aioredis.Redis] = None
_redis_listener_task: Optional[asyncio.Task[None]] = None


async def _broadcast(payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, default=str, allow_nan=False)
    dead: list[WebSocket] = []
    for ws in list(_websocket_clients):
        try:
            await ws.send_text(encoded)
        except Exception as exc:
            logger.debug("Removing disconnected WS client: %r", exc)
            dead.append(ws)
    for ws in dead:
        _websocket_clients.discard(ws)


async def _redis_pubsub_loop(client: aioredis.Redis) -> None:
    pubsub = client.pubsub()
    try:
        await pubsub.subscribe(REDIS_CHANNEL)
        logger.info("Subscribed FastAPI WS fan-out to Redis channel %s", REDIS_CHANNEL)
        async for message in pubsub.listen():
            if message.get("type") != "message":
                continue
            raw_data = message.get("data")
            try:
                if isinstance(raw_data, bytes):
                    raw_data = raw_data.decode("utf-8")
                parsed = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
                if isinstance(parsed, dict):
                    await _broadcast(parsed)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                logger.warning("Ignoring malformed Redis pub/sub payload: %r", exc)
    except asyncio.CancelledError:
        logger.debug("Redis pub/sub listener cancelled on shutdown")
        raise
    except Exception as exc:
        logger.warning("Redis pub/sub listener terminated: %r", exc)
    finally:
        try:
            await pubsub.unsubscribe(REDIS_CHANNEL)
            await pubsub.aclose()
        except Exception as exc:
            logger.debug("Redis pubsub cleanup error: %r", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _redis_client, _redis_listener_task
    # create_all cannot migrate existing tables. Do not silently boot a mixed schema.
    if get_database_url().startswith("sqlite"):
        def check_existing(conn):
            schema = inspect(conn)
            for name in schema.get_table_names():
                table = Base.metadata.tables.get(name)
                if table is not None and set(table.columns.keys()) - {c["name"] for c in schema.get_columns(name)}:
                    raise RuntimeError("Stop writers and run python -m custom.scripts.local_schema before startup.")

        async with get_session_factory()() as session:
            conn = await session.connection()
            await conn.run_sync(check_existing)
        await db_create_all()
    if not IS_VERCEL:
        try:
            async with get_session_factory()() as session:
                reconciled = await BacktestJobRepository(session).reconcile_interrupted(stale_minutes=0)
                await session.commit()
            if reconciled:
                logger.info("Reconciled %d interrupted backtest job(s) on startup", reconciled)
        except Exception as exc:
            logger.warning("Interrupted backtest job reconciliation skipped: %s", type(exc).__name__)
    redis_url = os.getenv("REDIS_URL", "").strip()
    if redis_url:
        try:
            client = aioredis.from_url(redis_url)
            await client.ping()
            _redis_client = client
            rate_limiter._redis = client
            _redis_listener_task = asyncio.create_task(_redis_pubsub_loop(client))
        except Exception as exc:
            logger.warning(
                "Redis unavailable at startup (%s); WS fan-out & rate limiter degraded to local mode", exc
            )
            _redis_client = None
    local_stream: Optional[asyncio.Task[None]] = None
    if not IS_VERCEL:
        local_stream = asyncio.create_task(_stream_local_snapshots())
    try:
        yield
    finally:
        if local_stream is not None:
            local_stream.cancel()
            await asyncio.gather(local_stream, return_exceptions=True)
        if _redis_listener_task is not None:
            _redis_listener_task.cancel()
            try:
                await _redis_listener_task
            except asyncio.CancelledError:
                logger.debug("Redis listener task cancelled cleanly")
            _redis_listener_task = None
        if _redis_client is not None:
            rate_limiter._redis = None
            await _redis_client.aclose()
            _redis_client = None


async def _stream_local_snapshots() -> None:
    """One DB reader per API process, only while local WS clients need it."""
    last_seen = None
    while True:
        if _websocket_clients and (_redis_listener_task is None or _redis_listener_task.done()):
            try:
                async with get_session_factory()() as session:
                    payload = await latest_markets(session)
                markets = payload["markets"]
                stamp = max((q["recorded_at_utc"] for q in markets.values()), default=None)
                if stamp and stamp != last_seen:
                    await _broadcast(
                        {"type": "snapshot", "data": {"collected_at_utc": stamp, "markets": markets}}
                    )
                    last_seen = stamp
            except Exception as exc:
                logger.warning("Local snapshot delivery failed: %r", exc)
        else:
            last_seen = None
        await asyncio.sleep(3)


@router.websocket("/api/v1/ws/live")
async def ws_live(websocket: WebSocket):
    await websocket.accept()
    _websocket_clients.add(websocket)
    try:
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text(
                    json.dumps({"type": "pong", "paper_trading_only": PAPER_TRADING_ONLY})
                )
    except WebSocketDisconnect:
        logger.debug("WebSocket klien terputus")
    finally:
        _websocket_clients.discard(websocket)


@router.get("/healthz")
async def healthz():
    return {
        "status": "ok",
        "paper_trading_only": PAPER_TRADING_ONLY,
        "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
        "redis_connected": _redis_listener_task is not None and not _redis_listener_task.done(),
        "database_backend": "postgresql" if get_database_url().startswith("postgresql") else "sqlite",
        "service": "api",
    }


@router.get("/readyz")
async def readyz(session: DBSession):
    await session.execute(text("SELECT 1"))
    return {
        "status": "ready",
        "paper_trading_only": PAPER_TRADING_ONLY,
        "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
    }
