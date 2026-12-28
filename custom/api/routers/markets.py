"""Universe, candles, market snapshots and order books."""

from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime, timezone
from typing import Annotated, Any, Optional

from fastapi import APIRouter, HTTPException, Query, status

from custom.api.deps import DBSession
from custom.api.services.accounts import ensure_utc
from custom.api.services.market_data import compute_whale_health_metrics, get_screener_rows, latest_markets
from custom.api.services.serverless import DEFAULT_SYMBOLS, ensure_serverless_live_snapshots
from custom.data import hyperliquid
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS, compute_timeframe_indicators
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.logging import get_logger
from custom.storage.repositories import SnapshotRepository

logger = get_logger(__name__)

router = APIRouter()


_CANDLE_CACHE_TTL_SECONDS = 5.0
_CANDLE_CACHE_MAX_PAGES = 128
_candle_cache: dict[tuple[str, str, int, int | None], tuple[float, dict[str, Any]]] = {}


_L2_CACHE_TTL_SECONDS = 10.0
_l2_cache: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}


@router.get("/api/v1/markets/screener")
async def markets_screener(
    q: Optional[str] = None,
    sort: str = "volume",
    order: str = "desc",
    limit: int = 100,
):
    """Full-universe Hyperliquid perpetuals screener with 20s server TTL cache."""
    try:
        rows, cached = await get_screener_rows()
    except Exception as exc:
        logger.warning("Failed to fetch Hyperliquid universe screener: %r", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Gagal memuat screener universe Hyperliquid: {exc}",
        )

    total_oi = sum(float(r.get("open_interest_usd") or 0.0) for r in rows)
    total_vol = sum(float(r.get("volume_24h_usd") or 0.0) for r in rows)
    pos_funding = sum(1 for r in rows if float(r.get("funding_rate_hourly") or 0.0) > 0.0)
    neg_funding = sum(1 for r in rows if float(r.get("funding_rate_hourly") or 0.0) < 0.0)
    gainers_cnt = sum(1 for r in rows if (r.get("change_24h_pct") or 0.0) > 0.0)
    losers_cnt = sum(1 for r in rows if (r.get("change_24h_pct") or 0.0) < 0.0)

    # Liquid subset for highlights (volume >= $500k or fallback to all)
    liquid = [r for r in rows if float(r.get("volume_24h_usd") or 0.0) >= 500_000.0] or rows
    with_chg = [r for r in liquid if r.get("change_24h_pct") is not None]
    top_gainers = sorted(with_chg, key=lambda r: float(r["change_24h_pct"]), reverse=True)[:5]
    top_losers = sorted(with_chg, key=lambda r: float(r["change_24h_pct"]))[:5]
    top_funding_pos = sorted(liquid, key=lambda r: float(r["funding_rate_annualized_pct"]), reverse=True)[:5]
    top_funding_neg = sorted(liquid, key=lambda r: float(r["funding_rate_annualized_pct"]))[:5]

    filtered = rows
    if q and q.strip():
        needle = q.strip().upper()
        filtered = [r for r in rows if needle in str(r.get("symbol", "")).upper()]

    sort_key_map = {
        "volume": lambda r: float(r.get("volume_24h_usd") or 0.0),
        "oi": lambda r: float(r.get("open_interest_usd") or 0.0),
        "funding": lambda r: float(r.get("funding_rate_annualized_pct") or 0.0),
        "change": lambda r: float(r["change_24h_pct"]) if r.get("change_24h_pct") is not None else -1e9,
        "premium": lambda r: float(r["premium_bps"]) if r.get("premium_bps") is not None else -1e9,
        "price": lambda r: float(r.get("mark_price") or 0.0),
        "symbol": lambda r: str(r.get("symbol") or ""),
    }
    key_fn = sort_key_map.get(sort.strip().lower(), sort_key_map["volume"])
    reverse = order.strip().lower() != "asc"
    sorted_rows = sorted(filtered, key=key_fn, reverse=reverse)
    safe_limit = max(1, min(int(limit), 300))

    return {
        "universe_count": len(rows),
        "filtered_count": len(filtered),
        "cached": cached,
        "totals": {
            "total_oi_usd": round(total_oi, 2),
            "total_volume_24h_usd": round(total_vol, 2),
            "positive_funding_count": pos_funding,
            "negative_funding_count": neg_funding,
            "gainers_count": gainers_cnt,
            "losers_count": losers_cnt,
        },
        "highlights": {
            "top_gainers": top_gainers,
            "top_losers": top_losers,
            "top_funding_pos": top_funding_pos,
            "top_funding_neg": top_funding_neg,
        },
        "items": sorted_rows[:safe_limit],
        "paper_trading_only": PAPER_TRADING_ONLY,
    }


def _running_ema_series(values: list[float], period: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(values)
    if len(values) < period or period <= 0:
        return out
    ema = sum(values[:period]) / float(period)
    out[period - 1] = round(ema, 6)
    alpha = 2.0 / (period + 1.0)
    for idx in range(period, len(values)):
        ema = alpha * values[idx] + (1.0 - alpha) * ema
        out[idx] = round(ema, 6)
    return out


@router.get("/api/v1/markets/overview")
async def markets_overview(session: DBSession, symbols: Optional[str] = None):
    """Unified read-only terminal overview from shared DB (0 direct Hyperliquid calls)."""
    await ensure_serverless_live_snapshots(session)
    repo = SnapshotRepository(session)
    sym_list = (
        tuple(s.strip().upper() for s in symbols.split(",") if s.strip()) if symbols else DEFAULT_SYMBOLS
    )
    markets_out: dict[str, Any] = {}
    adx_vals: list[float] = []
    er_vals: list[float] = []
    imbalance_vals: list[float] = []
    funding_vals: list[float] = []
    trending_count = 0

    for sym in sym_list:
        row = await repo.latest_market(sym)
        if row is None:
            continue
        ob_row = await repo.latest_orderbook(sym)
        raw = row.raw_json if isinstance(row.raw_json, dict) else {}
        tfs = raw.get("timeframes") if isinstance(raw.get("timeframes"), dict) else {}
        tf_1h = tfs.get("1h") if isinstance(tfs.get("1h"), dict) else {}
        adx_1h = tf_1h.get("adx_14")
        er_1h = tf_1h.get("efficiency_ratio_20")
        regime_1h = row.regime_1h or tf_1h.get("regime")
        if isinstance(adx_1h, (int, float)) and math.isfinite(adx_1h):
            adx_vals.append(float(adx_1h))
        if isinstance(er_1h, (int, float)) and math.isfinite(er_1h):
            er_vals.append(float(er_1h))
        if regime_1h == "trending":
            trending_count += 1
        imbalance_vals.append(float(row.imbalance_ratio))
        funding_vals.append(float(row.funding_rate_hourly))

        markets_out[sym] = {
            "symbol": sym,
            "mark_price": row.mark_price,
            "oracle_price": raw.get("oracle_price", row.mark_price),
            "change_24h_pct": raw.get("change_24h_pct"),
            "funding_rate_hourly": row.funding_rate_hourly,
            "funding_rate_annualized_pct": raw.get(
                "funding_rate_annualized_pct", row.funding_rate_hourly * 24.0 * 365.0 * 100.0
            ),
            "open_interest_usd": row.open_interest_usd,
            "volume_24h_usd": row.volume_24h_usd,
            "spread_bps": row.spread_bps,
            "imbalance_ratio": row.imbalance_ratio,
            "regime_1h": regime_1h,
            "recorded_at_utc": ensure_utc(row.recorded_at_utc).isoformat(),
            "orderbook": (
                {
                    "best_bid": ob_row.best_bid,
                    "best_ask": ob_row.best_ask,
                    "spread_bps": ob_row.spread_bps,
                    "imbalance_ratio": ob_row.imbalance_ratio,
                    "bid_depth_usd": ob_row.bid_depth_usd,
                    "ask_depth_usd": ob_row.ask_depth_usd,
                }
                if ob_row is not None
                else None
            ),
            "timeframes": tfs,
        }

    whale_rows = await repo.latest_whales(limit=25)
    whales_out = []
    total_tvl = 0.0
    bagholder_count = 0
    for w in whale_rows:
        health = compute_whale_health_metrics(w.positions_json or [])
        total_tvl += float(w.account_value_usd or 0.0)
        if health["underwater_long_pct"] > 50.0 or health["underwater_short_pct"] > 50.0:
            bagholder_count += 1
        whales_out.append(
            {
                "address": w.address,
                "label": w.label,
                "wallet_type": w.wallet_type,
                "account_value_usd": w.account_value_usd,
                "total_notional_usd": w.total_notional_usd,
                "positions_count": len(w.positions_json or []),
                "underwater_long_pct": health["underwater_long_pct"],
                "underwater_short_pct": health["underwater_short_pct"],
                "signal_quality": health["signal_quality"],
                "recorded_at_utc": ensure_utc(w.recorded_at_utc).isoformat(),
            }
        )

    delta_rows = await repo.list_whale_deltas(limit=20)
    flow_row = await repo.latest_exchange_flow()

    # Composite trend/regime pulse score (0-100) derived strictly from live indicators.
    avg_adx = sum(adx_vals) / len(adx_vals) if adx_vals else 0.0
    avg_er = sum(er_vals) / len(er_vals) if er_vals else 0.0
    avg_imb = sum(imbalance_vals) / len(imbalance_vals) if imbalance_vals else 0.0
    avg_fund_apr = (sum(funding_vals) / len(funding_vals) * 24.0 * 365.0 * 100.0) if funding_vals else 0.0
    trend_score = int(
        round(max(0.0, min(100.0, (min(avg_adx, 45.0) / 45.0) * 60.0 + min(avg_er, 0.5) / 0.5 * 40.0)))
    )
    regime_label = (
        "TRENDING" if trend_score >= 55 else ("TRANSITION" if trend_score >= 35 else "RANGING / CHOP")
    )

    return {
        "markets": markets_out,
        "whales": whales_out,
        "whale_totals": {
            "total_tvl_usd": round(total_tvl, 2),
            "tracked_wallets": len(whales_out),
            "bagholder_alerts": bagholder_count,
        },
        "deltas": [
            {
                "address": d.address,
                "label": d.label,
                "wallet_type": d.wallet_type,
                "symbol": d.symbol,
                "event_type": d.event_type,
                "side": d.side,
                "delta_notional_usd": d.delta_notional_usd,
                "new_notional_usd": d.new_notional_usd,
                "recorded_at_utc": ensure_utc(d.recorded_at_utc).isoformat(),
            }
            for d in delta_rows
        ],
        "exchange_flow": (
            {
                "status": flow_row.status,
                "net_inflow_eth": flow_row.net_inflow_eth,
                "net_inflow_usd_stablecoins": flow_row.net_inflow_usd_stablecoins,
                "recorded_at_utc": ensure_utc(flow_row.recorded_at_utc).isoformat(),
            }
            if flow_row is not None
            else {"status": "disabled_no_api_key", "net_inflow_eth": None, "net_inflow_usd_stablecoins": None}
        ),
        "pulse": {
            "trend_score": trend_score,
            "regime_label": regime_label,
            "trending_symbols": trending_count,
            "total_symbols": len(markets_out),
            "avg_adx_1h": round(avg_adx, 2),
            "avg_er_1h": round(avg_er, 3),
            "avg_imbalance": round(avg_imb, 3),
            "avg_funding_apr_pct": round(avg_fund_apr, 2),
        },
        "paper_trading_only": PAPER_TRADING_ONLY,
        "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
    }


@router.get("/api/v1/markets/{symbol}/candles")
async def markets_candles(
    symbol: str,
    interval: str = "1h",
    limit: int = 120,
    before: Annotated[
        int | None, Query(gt=0, le=253402300799, description="Exclusive open time in Unix seconds")
    ] = None,
):
    """Return a chronological page of real candles, optionally before a candle open."""
    sym = symbol.strip().upper()
    tf = interval.strip().lower()
    if tf not in TIMEFRAME_INTERVAL_MS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported interval '{interval}'. Expected one of {tuple(TIMEFRAME_INTERVAL_MS)}",
        )
    safe_limit = max(20, min(int(limit), 500))
    cache_key = (sym, tf, safe_limit, before)
    now_mono = time.monotonic()
    cached_entry = _candle_cache.get(cache_key)
    if cached_entry is not None and (now_mono - cached_entry[0]) < _CANDLE_CACHE_TTL_SECONDS:
        return {**cached_entry[1], "cached": True}

    try:
        candles = await asyncio.to_thread(
            hyperliquid.fetch_candles,
            sym,
            tf,  # type: ignore[arg-type]
            # Older snapshots can round the end down to a full interval. Keep
            # the boundary intact upstream, then exclude it locally. Reserve
            # another bar to tell whether there is a subsequent page.
            lookback_candles=safe_limit + (2 if before is not None else 1),
            end_time_ms=before * 1000 if before is not None else None,
            allow_empty=before is not None,
        )
    except Exception as exc:
        logger.warning("Failed to fetch live candles for %s (%s): %r", sym, tf, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Gagal memuat candle live Hyperliquid untuk {sym} ({tf}): {exc}",
        )

    # parse_candles already sorts and deduplicates. Enforce the cursor even
    # when the exchange rounds the end of the request up to a candle boundary.
    if before is not None:
        candles = [c for c in candles if c.timestamp_ms < before * 1000]
    has_more = len(candles) > safe_limit
    candles = candles[-safe_limit:]
    closes = [c.close for c in candles]
    ema20 = _running_ema_series(closes, 20)
    ema50 = _running_ema_series(closes, 50)
    indicators = compute_timeframe_indicators(tf, candles) if candles else None  # type: ignore[arg-type]

    payload = {
        "symbol": sym,
        "interval": tf,
        "cached": False,
        "has_more": has_more,
        "indicators": indicators.model_dump(mode="json") if indicators else {},
        "candles": [
            {
                "time": int(c.timestamp_ms // 1000),
                "open": c.open,
                "high": c.high,
                "low": c.low,
                "close": c.close,
                "volume": c.volume,
                "ema_20": ema20[idx],
                "ema_50": ema50[idx],
            }
            for idx, c in enumerate(candles)
        ],
    }
    _candle_cache.pop(cache_key, None)
    if len(_candle_cache) >= _CANDLE_CACHE_MAX_PAGES:
        _candle_cache.pop(next(iter(_candle_cache)))
    _candle_cache[cache_key] = (time.monotonic(), payload)
    return payload


@router.get("/api/v1/markets/latest")
async def markets_latest(session: DBSession, symbols: Optional[str] = None):
    return await latest_markets(session, symbols)


@router.get("/api/v1/markets/{symbol}/history")
async def markets_history(symbol: str, session: DBSession, limit: int = 200):
    sym = symbol.upper()
    repo = SnapshotRepository(session)
    rows = await repo.list_market_history(sym, limit=limit)
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Belum ada riwayat pasar untuk {sym}. Jalankan market ingestor terlebih dahulu.",
        )
    return {
        "symbol": sym,
        "history": [
            {
                "timestamp_ms": int(ensure_utc(row.recorded_at_utc).timestamp() * 1000),
                "recorded_at_utc": ensure_utc(row.recorded_at_utc).isoformat(),
                "mark_price": row.mark_price,
                "funding_rate_hourly": row.funding_rate_hourly,
                "open_interest_usd": row.open_interest_usd,
                "spread_bps": row.spread_bps,
                "imbalance_ratio": row.imbalance_ratio,
                "regime_1h": row.regime_1h,
            }
            for row in rows
        ],
    }


@router.get("/api/v1/markets/{symbol}/orderbook")
async def markets_orderbook(
    symbol: str,
    session: DBSession,
    live: bool = False,
    depth: int = 5,
):
    sym = symbol.strip().upper()
    safe_depth = max(1, min(int(depth), 20))
    if live:
        cache_key = (sym, safe_depth)
        now_mono = time.monotonic()
        cached_entry = _l2_cache.get(cache_key)
        if cached_entry is not None and (now_mono - cached_entry[0]) < _L2_CACHE_TTL_SECONDS:
            return {
                "symbol": sym,
                "available": True,
                "source": "hyperliquid_live",
                "cached": True,
                "orderbook": cached_entry[1],
            }
        try:
            ob_live = await asyncio.to_thread(hyperliquid.fetch_l2_book_levels, sym, top_n=safe_depth)
            ob_live["recorded_at_utc"] = datetime.now(timezone.utc).isoformat()
            _l2_cache[cache_key] = (now_mono, ob_live)
            return {
                "symbol": sym,
                "available": True,
                "source": "hyperliquid_live",
                "cached": False,
                "orderbook": ob_live,
            }
        except Exception as exc:
            logger.warning("Live L2 orderbook fetch failed for %s: %r", sym, exc)

    repo = SnapshotRepository(session)
    row = await repo.latest_orderbook(sym)
    if row is None:
        return {
            "symbol": sym,
            "available": False,
            "source": "none",
            "orderbook": None,
            "note": "Belum ada snapshot orderbook L2; jalankan market ingestor atau aktifkan live=true.",
        }
    return {
        "symbol": sym,
        "available": True,
        "source": "db_snapshot",
        "orderbook": {
            "best_bid": row.best_bid,
            "best_ask": row.best_ask,
            "spread_bps": row.spread_bps,
            "imbalance_ratio": row.imbalance_ratio,
            "bid_depth_usd": row.bid_depth_usd,
            "ask_depth_usd": row.ask_depth_usd,
            "bids": [],
            "asks": [],
            "recorded_at_utc": ensure_utc(row.recorded_at_utc).isoformat(),
        },
    }
