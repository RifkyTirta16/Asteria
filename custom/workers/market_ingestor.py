"""Shared Market Ingestion Worker (Fase 7).

Satu koneksi WebSocket Hyperliquid (`allMids` + `l2Book`) dan scheduler periodik REST
(`metaAndAssetCtxs`, `candleSnapshot`, `fundingHistory`, `clearinghouseState` whale,
opsional Etherscan V2) untuk semua simbol yang dikelola. Hasil ditulis ke database
melalui `SnapshotRepository` dan dipublish ke Redis Pub/Sub (`market.live`) agar
ratusan/ribuan user FastAPI tidak memukul API Hyperliquid secara langsung (anti HTTP 429).

100% read-only. Tanpa private key, tanpa eksekusi uang asli.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import signal
import time
from datetime import datetime, timezone
from typing import Any, Optional

import redis.asyncio as aioredis

from custom.logging import configure_logging, get_logger

logger = get_logger(__name__)

from custom.workers.market_alerts import evaluate_active_alerts
from custom.data.collector import collect_market_whale_snapshot
from custom.data.schemas import WhaleWalletSnapshot
from custom.data.ws_feed import HyperliquidWebSocketFeed
from custom.storage.db import create_all, get_engine, get_session_factory
from custom.storage.repositories import PortfolioRepository, SnapshotRepository

REDIS_CHANNEL = "market:live"
DEFAULT_SYMBOLS = ("BTC", "ETH", "SOL")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ts_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


class MarketIngestor:
    """Penyedot data pasar tunggal (shared) untuk seluruh pengguna web."""

    def __init__(
        self,
        symbols: Optional[tuple[str, ...]] = None,
        *,
        collection_interval_seconds: float = 5.0,
        redis_url: Optional[str] = None,
        database_url: Optional[str] = None,
        enable_redis: bool = True,
        db_path_for_test: Optional[str] = None,
        prune_every_n_cycles: int = 10,
        market_retention_hours: float = 24.0,
        aux_retention_minutes: float = 30.0,
        whale_delta_retention_hours: float = 168.0,
    ) -> None:
        self.symbols = symbols or DEFAULT_SYMBOLS
        self.collection_interval_seconds = max(1.0, float(collection_interval_seconds))
        self.redis_url = redis_url or os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.database_url = database_url or os.getenv("DATABASE_URL")
        self.enable_redis = enable_redis
        self.db_path_for_test = db_path_for_test
        self.prune_every_n_cycles = max(0, int(prune_every_n_cycles))
        self.market_retention_hours = max(0.5, float(market_retention_hours))
        self.aux_retention_minutes = max(1.0, float(aux_retention_minutes))
        self.whale_delta_retention_hours = max(1.0, float(whale_delta_retention_hours))

        self._redis: Optional[aioredis.Redis] = None
        self._engine = None
        self._session_factory = None
        self._ws_feed: Optional[HyperliquidWebSocketFeed] = None
        self._previous_whales: list[WhaleWalletSnapshot] = []
        self._last_published_mids: dict[str, float] = {}
        self._stop = asyncio.Event()

        # Health heartbeat
        self.last_tick_utc: Optional[datetime] = None
        self.ws_connected: bool = False
        self.rate_limit_429_count: int = 0
        self.collection_count: int = 0
        self.last_error: Optional[str] = None
        self.started_at_utc: Optional[datetime] = None

    # ------------------------------------------------------------------ setup

    async def _setup_storage(self) -> None:
        if self.db_path_for_test:
            url = f"sqlite+aiosqlite:///{self.db_path_for_test}"
        else:
            url = self.database_url
        self._engine = get_engine(url=url)
        await create_all(url=url)
        self._session_factory = get_session_factory()

    async def _setup_redis(self) -> None:
        if not self.enable_redis or not self.redis_url:
            self._redis = None
            return
        try:
            self._redis = aioredis.from_url(self.redis_url)
            await self._redis.ping()
            self.last_error = None
        except Exception as exc:  # Redis unavailable -> degrade honestly, keep working
            self._redis = None
            self.last_error = f"Redis unavailable (degraded): {exc}"

    async def _publish(self, channel: str, payload: dict[str, Any]) -> None:
        if self._redis is None:
            return
        try:
            await self._redis.publish(channel, json.dumps(payload, default=str, allow_nan=False))
        except Exception as exc:
            self.last_error = f"Redis publish failed: {exc}"

    # ---------------------------------------------------------------- collection

    @staticmethod
    async def _store_markets(repo, snapshot, *, source: str) -> None:
        for sym, market in (snapshot.markets or {}).items():
            await repo.add_market_snapshot(
                symbol=sym,
                source=source,
                recorded_at_utc=snapshot.collected_at_utc,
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

    async def collect_observation(self, factory) -> None:
        """Shared quotes only. No alerts, account scans, position exits or paid data."""
        snapshot = await asyncio.to_thread(
            collect_market_whale_snapshot,
            symbols=list(self.symbols),
            whale_watchlist=[],
            include_etherscan=False,
        )
        if not snapshot.markets:
            raise ValueError("No live markets")
        async with factory.begin() as session:
            repo = SnapshotRepository(session)
            await self._store_markets(repo, snapshot, source="m9_observe")
            for symbol in snapshot.markets:
                await repo.compact_observation(symbol, snapshot.collected_at_utc)
        self.last_tick_utc = snapshot.collected_at_utc
        self.collection_count += 1

    async def _collect_once(self) -> None:
        """Ambil satu snapshot pasar + whale, tulis DB, publish ke Redis."""
        assert self._session_factory is not None
        now = _utc_now()
        try:
            snapshot = await asyncio.to_thread(
                collect_market_whale_snapshot,
                symbols=list(self.symbols),
                include_etherscan=True,
                previous_whales=self._previous_whales or None,
            )
        except Exception as exc:
            if "429" in str(exc):
                self.rate_limit_429_count += 1
            self.last_error = f"collection failed: {type(exc).__name__}"
            logger.warning("Market collection cycle failed: %s", type(exc).__name__)
            return

        if snapshot.whales:
            self._previous_whales = list(snapshot.whales)

        # Persist to shared market plane.
        async with self._session_factory() as session:
            repo = SnapshotRepository(session)
            await self._store_markets(repo, snapshot, source="ingestor_rest")
            for whale in (snapshot.whales or []):
                await repo.add_whale_position(
                    address=whale.wallet,
                    label=whale.label,
                    wallet_type=whale.wallet_type,
                    account_value_usd=whale.account_value_usd,
                    total_notional_usd=whale.total_notional_usd,
                    positions_json=[p.model_dump(mode="json") for p in (whale.positions or [])],
                    fetch_error=whale.fetch_error,
                )
            for delta in (snapshot.whale_deltas or []):
                await repo.add_whale_delta(
                    address=delta.wallet,
                    label=delta.label,
                    wallet_type=delta.wallet_type,
                    symbol=delta.symbol,
                    event_type=delta.event_type,
                    side=delta.side,
                    delta_notional_usd=delta.delta_notional_usd,
                    new_notional_usd=delta.curr_notional_usd,
                )
            if snapshot.onchain_flows is not None:
                await repo.add_exchange_flow(
                    status=snapshot.onchain_flows.status,
                    net_inflow_eth=snapshot.onchain_flows.net_inflow_eth,
                    net_inflow_usd_stablecoins=snapshot.onchain_flows.net_inflow_usd_stablecoins,
                    raw_json=snapshot.onchain_flows.model_dump(mode="json"),
                )
            live_marks = {
                sym.upper(): float(m.mark_price)
                for sym, m in (snapshot.markets or {}).items()
                if m.mark_price is not None and math.isfinite(float(m.mark_price)) and float(m.mark_price) > 0.0
            }
            if live_marks:
                auto_closed = await PortfolioRepository(session).evaluate_all_accounts_sl_tp(
                    live_marks, funding_rates={sym.upper(): m.funding_rate_hourly for sym, m in snapshot.markets.items()}
                )
                if auto_closed:
                    logger.info(
                        "Paper SL/TP/Liq engine auto-closed %d position(s)", len(auto_closed),
                    )
            await session.commit()

        self.last_tick_utc = now
        self.collection_count += 1
        self.ws_connected = self._ws_feed is not None and self._ws_feed.is_running

        if self.prune_every_n_cycles > 0 and (
            self.collection_count == 1 or self.collection_count % self.prune_every_n_cycles == 0
        ):
            try:
                async with self._session_factory() as prune_session:
                    prune_stats = await SnapshotRepository(prune_session).prune_snapshots(
                        now_utc=now,
                        market_retention_hours=self.market_retention_hours,
                        aux_retention_minutes=self.aux_retention_minutes,
                        whale_delta_retention_hours=self.whale_delta_retention_hours,
                    )
                    await prune_session.commit()
                if any(prune_stats.values()):
                    logger.info("Snapshot retention pruned/compacted: %s", prune_stats)
            except Exception as exc:
                logger.warning("Snapshot retention prune failed: %s", type(exc).__name__)

        # Publish latest snapshot to Redis for WebSocket fan-out.
        payload = {
            "collected_at_utc": snapshot.collected_at_utc.isoformat(),
            "symbols": list((snapshot.markets or {}).keys()),
            "markets": {
                sym: {
                    "symbol": sym,
                    "mark_price": m.mark_price,
                    "funding_rate_hourly": m.funding_rate_hourly,
                    "open_interest_usd": m.open_interest_usd,
                    "volume_24h_usd": m.volume_24h_usd,
                    "spread_bps": m.orderbook.spread_bps,
                    "imbalance_ratio": m.orderbook.imbalance_ratio,
                    "regime_1h": (m.timeframes.get("1h").regime if m.timeframes.get("1h") else None),
                }
                for sym, m in (snapshot.markets or {}).items()
            },
            "whale_count": len(snapshot.whales or []),
            "delta_count": len(snapshot.whale_deltas or []),
        }
        await self._publish(REDIS_CHANNEL, {"type": "snapshot", "data": payload})

        # Alert failures must not roll back market data or paper stop processing.
        try:
            await evaluate_active_alerts(self._session_factory, payload["markets"])
        except Exception as exc:
            logger.warning("Automatic alert evaluation failed: %r", exc)

    async def _publish_ws_ticks(self) -> None:
        """Publish live WebSocket mid-price ticks to Redis if changed."""
        if self._ws_feed is None or self._redis is None:
            return
        mids = self._ws_feed.latest_mids()
        changed = {
            sym: price
            for sym, price in mids.items()
            if sym in self.symbols
            and math.isfinite(price)
            and self._last_published_mids.get(sym) != price
        }
        if not changed:
            return
        self._last_published_mids.update(changed)
        self.last_tick_utc = _utc_now()
        self.ws_connected = self._ws_feed.is_running
        await self._publish(
            REDIS_CHANNEL,
            {
                "type": "ticks",
                "data": {
                    "recorded_at_utc": self.last_tick_utc.isoformat(),
                    "mids": changed,
                },
            },
        )

    # ---------------------------------------------------------------- run loop

    async def run_forever(self) -> None:
        await self._setup_storage()
        await self._setup_redis()
        self.started_at_utc = _utc_now()

        # Live WS feed for real-time ticks (published to Redis).
        self._ws_feed = HyperliquidWebSocketFeed(list(self.symbols)).start()

        try:
            while not self._stop.is_set():
                await self._collect_once()
                deadline = time.monotonic() + self.collection_interval_seconds
                while not self._stop.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    await self._publish_ws_ticks()
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=min(1.0, remaining))
                    except asyncio.TimeoutError:
                        logger.debug("ws tick wait slice elapsed")
        finally:
            if self._ws_feed is not None:
                self._ws_feed.stop()
            if self._redis is not None:
                await self._redis.aclose()
            if self._engine is not None:
                await self._engine.dispose()

    def stop(self) -> None:
        self._stop.set()

    def health(self) -> dict[str, Any]:
        return {
            "ingestor": "ok",
            "started_at_utc": self.started_at_utc.isoformat() if self.started_at_utc else None,
            "last_tick_utc": self.last_tick_utc.isoformat() if self.last_tick_utc else None,
            "ws_connected": self.ws_connected,
            "redis_enabled": self._redis is not None,
            "rate_limit_429_count": self.rate_limit_429_count,
            "collection_count": self.collection_count,
            "symbols": list(self.symbols),
            "last_error": self.last_error,
        }


async def run_ingestor_once(
    symbols: Optional[tuple[str, ...]] = None,
    *,
    database_url: Optional[str] = None,
) -> dict[str, Any]:
    """Koleksi sekali (untuk smoke test / CLI), tanpa loop."""
    ing = MarketIngestor(symbols=symbols, database_url=database_url, enable_redis=False)
    await ing._setup_storage()
    await ing._collect_once()
    health = ing.health()
    if ing._engine is not None:
        await ing._engine.dispose()
    return health


def _run_cli() -> None:
    configure_logging()
    raw_syms = os.getenv("SYMBOLS", "BTC,ETH,SOL")
    symbols = tuple(s.strip().upper() for s in raw_syms.split(",") if s.strip()) or DEFAULT_SYMBOLS
    interval = float(os.getenv("COLLECTION_INTERVAL_SECONDS", "30"))
    prune_every = int(os.getenv("SNAPSHOT_PRUNE_EVERY_CYCLES", "10"))
    market_retention_hours = float(os.getenv("SNAPSHOT_MARKET_RETENTION_HOURS", "24"))
    aux_retention_minutes = float(os.getenv("SNAPSHOT_AUX_RETENTION_MINUTES", "30"))
    whale_delta_retention_hours = float(os.getenv("SNAPSHOT_WHALE_DELTA_RETENTION_HOURS", "168"))
    ingestor = MarketIngestor(
        symbols=symbols,
        collection_interval_seconds=interval,
        prune_every_n_cycles=prune_every,
        market_retention_hours=market_retention_hours,
        aux_retention_minutes=aux_retention_minutes,
        whale_delta_retention_hours=whale_delta_retention_hours,
    )

    async def _main() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, ingestor.stop)
            except NotImplementedError:
                logger.debug("Signal handler %s not supported on this platform", sig)
        logger.info(
            "Starting Asteria MarketIngestor (symbols=%s, interval=%.1fs)",
            ",".join(symbols),
            interval,
        )
        await ingestor.run_forever()

    asyncio.run(_main())


__all__ = [
    "MarketIngestor",
    "run_ingestor_once",
    "REDIS_CHANNEL",
    "DEFAULT_SYMBOLS",
]

if __name__ == "__main__":
    _run_cli()
