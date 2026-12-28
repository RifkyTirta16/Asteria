"""Shared screener cache and real market snapshots for the desk and paper orders."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import HTTPException, status

from custom.api.deps import DBSession
from custom.api.services.accounts import ensure_utc
from custom.api.services.serverless import DEFAULT_SYMBOLS, ensure_serverless_live_snapshots
from custom.data import hyperliquid
from custom.data.hyperliquid import compute_timeframe_indicators
from custom.data.schemas import (
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.logging import get_logger
from custom.storage.repositories import SnapshotRepository

logger = get_logger(__name__)


def compute_whale_health_metrics(positions_json: list[dict[str, Any]]) -> dict[str, Any]:
    long_total = 0.0
    long_uw = 0.0
    short_total = 0.0
    short_uw = 0.0
    for pos in positions_json or []:
        notional = abs(float(pos.get("notional_usd") or 0.0))
        if notional <= 0.0:
            continue
        side = str(pos.get("side") or "").upper()
        upnl = float(pos.get("unrealized_pnl_usd") or 0.0)
        is_uw = bool(pos.get("is_underwater")) if "is_underwater" in pos else (upnl < 0.0)
        if side == "LONG":
            long_total += notional
            if is_uw:
                long_uw += notional
        elif side == "SHORT":
            short_total += notional
            if is_uw:
                short_uw += notional

    uw_long_pct = round((long_uw / long_total) * 100.0, 2) if long_total > 0.0 else 0.0
    uw_short_pct = round((short_uw / short_total) * 100.0, 2) if short_total > 0.0 else 0.0
    total = long_total + short_total
    if total <= 0.0:
        quality = "neutral"
    elif (long_total >= short_total and uw_long_pct > 50.0) or (
        short_total > long_total and uw_short_pct > 50.0
    ):
        quality = "underwater_bagholders"
    elif (long_total > 0.0 and uw_long_pct <= 25.0) or (short_total > 0.0 and uw_short_pct <= 25.0):
        quality = "high"
    else:
        quality = "mixed"
    return {
        "underwater_long_pct": uw_long_pct,
        "underwater_short_pct": uw_short_pct,
        "signal_quality": quality,
    }


_ONDEMAND_CACHE_TTL_SECONDS = 15.0
_ondemand_market_cache: dict[str, tuple[float, PerpMarketData]] = {}


async def _fetch_live_perp_market_on_demand(symbol: str) -> PerpMarketData:
    """Build a real PerpMarketData on demand for any active Hyperliquid contract."""
    sym = symbol.strip().upper()
    now_mono = time.monotonic()
    cached = _ondemand_market_cache.get(sym)
    if cached is not None and (now_mono - cached[0]) < _ONDEMAND_CACHE_TTL_SECONDS:
        return cached[1]

    scr_rows, _ = await get_screener_rows()
    meta = next((r for r in scr_rows if str(r.get("symbol", "")).upper() == sym), None)
    if meta is None:
        raise ValueError(f"Simbol '{sym}' tidak ditemukan di universe perpetual Hyperliquid.")

    ob_dict, candles_1h, candles_4h = await asyncio.gather(
        asyncio.to_thread(hyperliquid.fetch_l2_book_levels, sym, top_n=10),
        asyncio.to_thread(hyperliquid.fetch_candles, sym, "1h", lookback_candles=100),
        asyncio.to_thread(hyperliquid.fetch_candles, sym, "4h", lookback_candles=100),
    )
    ob = OrderbookSummary(
        best_bid=float(ob_dict["best_bid"]),
        best_ask=float(ob_dict["best_ask"]),
        mid_price=float(ob_dict["mid_price"]),
        spread_bps=float(ob_dict["spread_bps"]),
        bid_notional_top_n=float(ob_dict["bid_depth_usd"]),
        ask_notional_top_n=float(ob_dict["ask_depth_usd"]),
        imbalance_ratio=max(-1.0, min(1.0, float(ob_dict["imbalance_ratio"]))),
        levels=max(1, int(ob_dict.get("levels") or 10)),
    )
    tf_1h = compute_timeframe_indicators("1h", candles_1h)
    tf_4h = compute_timeframe_indicators("4h", candles_4h)

    perp = PerpMarketData(
        symbol=sym,
        mark_price=float(meta["mark_price"]),
        oracle_price=meta.get("oracle_price"),
        mid_price=meta.get("mid_price"),
        funding_rate_hourly=float(meta["funding_rate_hourly"]),
        funding_rate_annualized_pct=float(meta["funding_rate_annualized_pct"]),
        open_interest_coins=float(meta["open_interest_coins"]),
        open_interest_usd=float(meta["open_interest_usd"]),
        volume_24h_usd=float(meta["volume_24h_usd"]),
        prev_day_price=meta.get("prev_day_price"),
        change_24h_pct=meta.get("change_24h_pct"),
        orderbook=ob,
        timeframes={"1h": tf_1h, "4h": tf_4h},
    )
    _ondemand_market_cache[sym] = (now_mono, perp)
    return perp


def fresh_quote(recorded_at: datetime) -> bool:
    return 0 <= (datetime.now(timezone.utc) - ensure_utc(recorded_at)).total_seconds() <= 120


async def build_snapshot_from_db(
    session: DBSession,
    symbol: str,
    *,
    allow_live_fetch: bool = False,
) -> tuple[MarketWhaleSnapshot, PerpMarketData]:
    """Reconstruct a real MarketWhaleSnapshot from DB rows (or on-demand Hyperliquid when opted-in)."""
    sym = symbol.upper()
    repo = SnapshotRepository(session)
    mkt_row = await repo.latest_market(sym)
    perp_market: Optional[PerpMarketData] = None
    snapshot_source = "db_snapshot"
    collected_at = datetime.now(timezone.utc)

    should_fetch_live = mkt_row is None or not fresh_quote(mkt_row.recorded_at_utc) or (
        allow_live_fetch and (mkt_row.source or "") == "hyperliquid_on_demand"
    )
    if should_fetch_live:
        if not allow_live_fetch:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Belum ada snapshot pasar terbaru untuk {sym}. Jalankan market ingestor terlebih dahulu.",
            )
        try:
            perp_market = await _fetch_live_perp_market_on_demand(sym)
        except Exception as exc:
            logger.warning("On-demand live market build failed for %s: %r", sym, exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Gagal memuat data live Hyperliquid untuk {sym}: {exc}",
            )
        snapshot_source = "hyperliquid_on_demand"
        # Persist the real snapshot so subsequent copilot confirm/portfolio/close share it.
        tf_1h = perp_market.timeframes.get("1h")
        await repo.add_market_snapshot(
            symbol=sym,
            mark_price=perp_market.mark_price,
            funding_rate_hourly=perp_market.funding_rate_hourly,
            open_interest_usd=perp_market.open_interest_usd,
            volume_24h_usd=perp_market.volume_24h_usd,
            spread_bps=perp_market.orderbook.spread_bps,
            imbalance_ratio=perp_market.orderbook.imbalance_ratio,
            regime_1h=tf_1h.regime if tf_1h is not None else None,
            source=snapshot_source,
            raw_json=perp_market.model_dump(mode="json"),
        )
        await repo.add_orderbook_l2(
            symbol=sym,
            best_bid=perp_market.orderbook.best_bid,
            best_ask=perp_market.orderbook.best_ask,
            spread_bps=perp_market.orderbook.spread_bps,
            imbalance_ratio=perp_market.orderbook.imbalance_ratio,
            bid_depth_usd=perp_market.orderbook.bid_notional_top_n,
            ask_depth_usd=perp_market.orderbook.ask_notional_top_n,
            raw_json=perp_market.orderbook.model_dump(mode="json"),
        )
        await session.flush()
    else:
        collected_at = ensure_utc(mkt_row.recorded_at_utc)
        snapshot_source = mkt_row.source or "db_snapshot"

    if (
        perp_market is None
        and mkt_row is not None
        and isinstance(mkt_row.raw_json, dict)
        and mkt_row.raw_json.get("symbol")
        and mkt_row.raw_json.get("orderbook")
    ):
        try:
            perp_market = PerpMarketData.model_validate(mkt_row.raw_json)
        except Exception as exc:
            logger.warning("Failed to validate stored raw_json for %s: %r", sym, exc)

    if perp_market is None and mkt_row is not None:
        ob_row = await repo.latest_orderbook(sym)
        mark = float(mkt_row.mark_price)
        if ob_row is not None and ob_row.best_bid > 0 and ob_row.best_ask > 0:
            ob = OrderbookSummary(
                best_bid=float(ob_row.best_bid),
                best_ask=float(ob_row.best_ask),
                mid_price=(float(ob_row.best_bid) + float(ob_row.best_ask)) / 2.0,
                spread_bps=float(ob_row.spread_bps),
                bid_notional_top_n=float(ob_row.bid_depth_usd),
                ask_notional_top_n=float(ob_row.ask_depth_usd),
                imbalance_ratio=max(-1.0, min(1.0, float(ob_row.imbalance_ratio))),
                levels=10,
            )
        else:
            half_spread = max(1e-6, mark * (max(0.0, float(mkt_row.spread_bps)) / 20_000.0))
            ob = OrderbookSummary(
                best_bid=max(1e-6, mark - half_spread),
                best_ask=mark + half_spread,
                mid_price=mark,
                spread_bps=max(0.0, float(mkt_row.spread_bps)),
                bid_notional_top_n=0.0,
                ask_notional_top_n=0.0,
                imbalance_ratio=max(-1.0, min(1.0, float(mkt_row.imbalance_ratio))),
                levels=0,
            )
        perp_market = PerpMarketData(
            symbol=sym,
            mark_price=mark,
            oracle_price=float(mkt_row.index_price) if mkt_row.index_price else mark,
            mid_price=ob.mid_price,
            funding_rate_hourly=float(mkt_row.funding_rate_hourly),
            funding_rate_annualized_pct=float(mkt_row.funding_rate_hourly) * 24.0 * 365.0 * 100.0,
            open_interest_coins=(float(mkt_row.open_interest_usd) / mark) if mark > 0 else 0.0,
            open_interest_usd=float(mkt_row.open_interest_usd),
            volume_24h_usd=float(mkt_row.volume_24h_usd),
            orderbook=ob,
            timeframes={},
        )

    whale_rows = await repo.latest_whales(limit=25)
    whales: list[WhaleWalletSnapshot] = []
    for wrow in whale_rows:
        parsed_positions: list[WhalePosition] = []
        for pdict in wrow.positions_json or []:
            try:
                parsed_positions.append(WhalePosition.model_validate(pdict))
            except Exception as exc:
                logger.debug("Skipping unparseable whale position row: %r", exc)
        whales.append(
            WhaleWalletSnapshot(
                wallet=wrow.address,
                label=wrow.label,
                wallet_type=wrow.wallet_type
                if wrow.wallet_type
                in ("directional_whale", "market_maker_vault", "allocator_vault", "unknown")
                else "unknown",
                account_value_usd=float(wrow.account_value_usd),
                withdrawable_usd=0.0,
                total_notional_usd=float(wrow.total_notional_usd),
                positions=parsed_positions,
                fetch_error=wrow.fetch_error,
            )
        )

    flow_row = await repo.latest_exchange_flow()
    if flow_row is not None and isinstance(flow_row.raw_json, dict) and flow_row.raw_json.get("status"):
        try:
            onchain = OnChainFlowSummary.model_validate(flow_row.raw_json)
        except Exception as exc:
            logger.debug("Falling back to minimal OnChainFlowSummary: %r", exc)
            onchain = OnChainFlowSummary(
                status=flow_row.status
                if flow_row.status in ("ok", "disabled_no_api_key", "error")
                else "disabled_no_api_key",
                reason="Loaded from stored exchange flow snapshot",
                net_inflow_eth=flow_row.net_inflow_eth,
                net_inflow_usd_stablecoins=flow_row.net_inflow_usd_stablecoins,
            )
    else:
        onchain = OnChainFlowSummary(
            status="disabled_no_api_key",
            reason="No Etherscan flow snapshot stored yet.",
        )

    assert perp_market is not None
    snapshot = MarketWhaleSnapshot(
        collected_at_utc=collected_at,
        source=snapshot_source,
        symbols=[sym],
        markets={sym: perp_market},
        whales=whales,
        onchain_flows=onchain,
    )
    return snapshot, perp_market


_SCREENER_CACHE_TTL_SECONDS = 20.0
_screener_cache: Optional[tuple[float, list[dict[str, Any]]]] = None


async def get_screener_rows() -> tuple[list[dict[str, Any]], bool]:
    """Fetch full Hyperliquid perp universe with 20s shared TTL cache."""
    global _screener_cache
    now_mono = time.monotonic()
    if _screener_cache is not None and (now_mono - _screener_cache[0]) < _SCREENER_CACHE_TTL_SECONDS:
        return _screener_cache[1], True
    rows = await asyncio.to_thread(hyperliquid.fetch_universe_screener)
    _screener_cache = (now_mono, rows)
    return rows, False


async def load_quotes_map_for_symbols(
    session: DBSession,
    symbols: list[str],
) -> dict[str, dict[str, Any]]:
    quotes: dict[str, dict[str, Any]] = {}
    if not symbols:
        return quotes
    try:
        rows, _ = await get_screener_rows()
        for r in rows:
            sym = str(r.get("symbol") or "").upper()
            if sym:
                quotes[sym] = r
    except Exception as exc:
        logger.warning("Screener quotes unavailable for watchlist/alerts; falling back to DB: %r", exc)

    snap_repo = SnapshotRepository(session)
    for raw_sym in symbols:
        sym = raw_sym.strip().upper()
        if sym in quotes:
            continue
        row = await snap_repo.latest_market(sym)
        if row is not None and fresh_quote(row.recorded_at_utc):
            raw = row.raw_json if isinstance(row.raw_json, dict) else {}
            quotes[sym] = {
                "symbol": sym,
                "mark_price": float(row.mark_price),
                "change_24h_pct": raw.get("change_24h_pct"),
                "funding_rate_hourly": float(row.funding_rate_hourly),
                "funding_rate_annualized_pct": raw.get(
                    "funding_rate_annualized_pct", float(row.funding_rate_hourly) * 24.0 * 365.0 * 100.0
                ),
                "open_interest_usd": float(row.open_interest_usd),
                "volume_24h_usd": float(row.volume_24h_usd),
            }
    return quotes


async def latest_markets(session: DBSession, symbols: Optional[str] = None) -> dict[str, Any]:
    """Single snapshot representation for HTTP and the local WebSocket reader."""
    await ensure_serverless_live_snapshots(session)
    repo = SnapshotRepository(session)
    sym_list = (
        tuple(s.strip().upper() for s in symbols.split(",") if s.strip()) if symbols else DEFAULT_SYMBOLS
    )
    out: dict[str, Any] = {}
    for sym in sym_list:
        row = await repo.latest_market(sym)
        if row:
            out[sym] = {
                "symbol": sym,
                "mark_price": row.mark_price,
                "funding_rate_hourly": row.funding_rate_hourly,
                "open_interest_usd": row.open_interest_usd,
                "volume_24h_usd": row.volume_24h_usd,
                "spread_bps": row.spread_bps,
                "imbalance_ratio": row.imbalance_ratio,
                "regime_1h": row.regime_1h,
                "recorded_at_utc": ensure_utc(row.recorded_at_utc).isoformat(),
            }
    return {"markets": out, "paper_trading_only": PAPER_TRADING_ONLY}
