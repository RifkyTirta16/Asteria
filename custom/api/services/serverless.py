"""Lazy database bootstrap and live ingestion for serverless requests."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from custom.data.collector import collect_market_whale_snapshot
from custom.logging import get_logger
from custom.storage.db import create_all as db_create_all
from custom.storage.repositories import SnapshotRepository

logger = get_logger(__name__)


DEFAULT_SYMBOLS = ("BTC", "ETH", "SOL")


IS_VERCEL: bool = bool(os.getenv("VERCEL"))
_serverless_bootstrapped: bool = False
_serverless_bootstrap_lock = asyncio.Lock()
_serverless_seed_lock = asyncio.Lock()
_serverless_last_seed_mono: float = 0.0
_SERVERLESS_SEED_TTL_SECONDS = 45.0


async def ensure_serverless_db_ready() -> None:
    global _serverless_bootstrapped
    if _serverless_bootstrapped:
        return
    async with _serverless_bootstrap_lock:
        if _serverless_bootstrapped:
            return
        # Idempotently ensures all 18 tables exist on both Neon Postgres & ephemeral SQLite
        await db_create_all()
        _serverless_bootstrapped = True


async def ensure_serverless_live_snapshots(session: Any) -> None:
    """On Vercel serverless (no persistent ingestor daemon), seed real Hyperliquid data lazily."""
    global _serverless_last_seed_mono
    if not IS_VERCEL:
        return
    await ensure_serverless_db_ready()
    now_mono = time.monotonic()
    if (
        _serverless_last_seed_mono > 0.0
        and (now_mono - _serverless_last_seed_mono) < _SERVERLESS_SEED_TTL_SECONDS
    ):
        return
    async with _serverless_seed_lock:
        now_mono = time.monotonic()
        if (
            _serverless_last_seed_mono > 0.0
            and (now_mono - _serverless_last_seed_mono) < _SERVERLESS_SEED_TTL_SECONDS
        ):
            return
        try:
            snapshot = await asyncio.to_thread(
                collect_market_whale_snapshot,
                symbols=list(DEFAULT_SYMBOLS),
                include_etherscan=False,
            )
        except Exception as exc:
            logger.warning("Serverless Hyperliquid live seed failed: %r", exc)
            return

        repo = SnapshotRepository(session)
        for sym, market in (snapshot.markets or {}).items():
            await repo.add_market_snapshot(
                symbol=sym,
                source="hyperliquid_serverless",
                mark_price=market.mark_price,
                funding_rate_hourly=market.funding_rate_hourly,
                open_interest_usd=market.open_interest_usd,
                volume_24h_usd=market.volume_24h_usd,
                spread_bps=market.orderbook.spread_bps,
                imbalance_ratio=market.orderbook.imbalance_ratio,
                regime_1h=(market.timeframes.get("1h").regime if market.timeframes.get("1h") else None),
                raw_json=market.model_dump(mode="json"),
            )
            await repo.add_orderbook_l2(
                symbol=sym,
                best_bid=market.orderbook.best_bid,
                best_ask=market.orderbook.best_ask,
                spread_bps=market.orderbook.spread_bps,
                imbalance_ratio=market.orderbook.imbalance_ratio,
                bid_depth_usd=market.orderbook.bid_notional_top_n,
                ask_depth_usd=market.orderbook.ask_notional_top_n,
                raw_json=market.orderbook.model_dump(mode="json"),
            )
        for whale in snapshot.whales or []:
            await repo.add_whale_position(
                address=whale.wallet,
                label=whale.label,
                wallet_type=whale.wallet_type,
                account_value_usd=whale.account_value_usd,
                total_notional_usd=whale.total_notional_usd,
                positions_json=[p.model_dump(mode="json") for p in (whale.positions or [])],
                fetch_error=whale.fetch_error,
            )
        await session.commit()
        _serverless_last_seed_mono = time.monotonic()
