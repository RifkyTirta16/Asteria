"""Correlation matrix, news and whale activity."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, status

from custom.api.deps import DBSession
from custom.api.services.accounts import ensure_utc
from custom.api.services.market_data import compute_whale_health_metrics, get_screener_rows
from custom.api.services.serverless import ensure_serverless_live_snapshots
from custom.data import hyperliquid
from custom.data.analytics import compute_correlation_and_vol_matrix
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.news import fetch_live_crypto_news
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.logging import get_logger
from custom.storage.repositories import SnapshotRepository

logger = get_logger(__name__)

router = APIRouter()


_ANALYTICS_CACHE_TTL_SECONDS = 60.0
_analytics_cache: dict[tuple[tuple[str, ...], str, int], tuple[float, dict[str, Any]]] = {}

_NEWS_CACHE_TTL_SECONDS = 120.0
_news_cache: Optional[tuple[float, dict[str, Any]]] = None


@router.get("/api/v1/analytics/matrix")
async def analytics_matrix(
    symbols: str = "BTC,ETH,SOL,HYPE,DOGE,SUI",
    interval: str = "1h",
    limit: int = 120,
):
    """Cross-asset Pearson correlation matrix, realized vol, beta vs BTC & funding carry."""
    tf = interval.strip().lower()
    if tf not in TIMEFRAME_INTERVAL_MS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported interval '{interval}'. Expected one of {tuple(TIMEFRAME_INTERVAL_MS)}",
        )
    sym_list = tuple(dict.fromkeys(s.strip().upper() for s in symbols.split(",") if s.strip()))[:8]
    if len(sym_list) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Minimal 2 simbol diperlukan untuk matriks korelasi.",
        )
    safe_limit = max(30, min(int(limit), 240))
    cache_key = (sym_list, tf, safe_limit)
    now_mono = time.monotonic()
    cached_entry = _analytics_cache.get(cache_key)
    if cached_entry is not None and (now_mono - cached_entry[0]) < _ANALYTICS_CACHE_TTL_SECONDS:
        return {**cached_entry[1], "cached": True}

    screener_by_sym: dict[str, dict[str, Any]] = {}
    try:
        scr_rows, _ = await get_screener_rows()
        screener_by_sym = {str(r["symbol"]).upper(): r for r in scr_rows}
    except Exception as exc:
        logger.warning("Screener metadata unavailable during analytics matrix: %r", exc)

    sem = asyncio.Semaphore(3)
    candles_by_sym: dict[str, Any] = {}
    errors: dict[str, str] = {}

    async def _fetch_one(sym: str) -> None:
        async with sem:
            try:
                candles = await asyncio.to_thread(
                    hyperliquid.fetch_candles,
                    sym,
                    tf,  # type: ignore[arg-type]
                    lookback_candles=safe_limit,
                )
                candles_by_sym[sym] = candles
            except Exception as exc:
                errors[sym] = str(exc)[:140]

    await asyncio.gather(*[_fetch_one(s) for s in sym_list])

    if len(candles_by_sym) < 2:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Gagal memuat candle yang cukup untuk matriks analitik: {errors}",
        )

    ordered_candles = {s: candles_by_sym[s] for s in sym_list if s in candles_by_sym}
    result = compute_correlation_and_vol_matrix(
        ordered_candles,
        screener_by_sym,
        interval=tf,  # type: ignore[arg-type]
    )
    payload = {
        **result,
        "errors": errors,
        "cached": False,
        "computed_at_utc": datetime.now(timezone.utc).isoformat(),
        "paper_trading_only": PAPER_TRADING_ONLY,
    }
    _analytics_cache[cache_key] = (now_mono, payload)
    return payload


@router.get("/api/v1/news/latest")
async def news_latest(
    q: Optional[str] = None,
    tag: Optional[str] = None,
    limit: int = 40,
):
    """Live public crypto & macro RSS news wire with 120s server TTL cache."""
    global _news_cache
    now_mono = time.monotonic()
    cached = False
    if _news_cache is not None and (now_mono - _news_cache[0]) < _NEWS_CACHE_TTL_SECONDS:
        base_payload = _news_cache[1]
        cached = True
    else:
        base_payload = await fetch_live_crypto_news()
        _news_cache = (now_mono, base_payload)

    items = list(base_payload.get("items") or [])
    if tag and tag.strip() and tag.strip().upper() != "ALL":
        want_tag = tag.strip().upper()
        items = [it for it in items if want_tag in (it.get("tags") or [])]
    if q and q.strip():
        needle = q.strip().lower()
        items = [
            it
            for it in items
            if needle in str(it.get("title", "")).lower() or needle in str(it.get("summary", "")).lower()
        ]
    safe_limit = max(1, min(int(limit), 100))
    return {
        "fetched_at_utc": base_payload.get("fetched_at_utc"),
        "cached": cached,
        "sources_status": base_payload.get("sources_status", []),
        "sentiment_note": base_payload.get("sentiment_note", ""),
        "total_items": len(items),
        "items": items[:safe_limit],
    }


@router.get("/api/v1/whales/latest")
async def whales_latest(session: DBSession, limit: int = 50):
    await ensure_serverless_live_snapshots(session)
    repo = SnapshotRepository(session)
    rows = await repo.latest_whales(limit=limit)
    flow_row = await repo.latest_exchange_flow()
    whales_out = []
    for w in rows:
        health = compute_whale_health_metrics(w.positions_json or [])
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
                "fetch_error": w.fetch_error,
                "recorded_at_utc": ensure_utc(w.recorded_at_utc).isoformat(),
            }
        )
    note = "" if whales_out else "Belum ada snapshot whale; jalankan market ingestor."
    return {
        "whales": whales_out,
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
        "note": note,
        "paper_trading_only": PAPER_TRADING_ONLY,
    }


@router.get("/api/v1/whales/deltas")
async def whales_deltas(session: DBSession, limit: int = 50, symbol: Optional[str] = None):
    repo = SnapshotRepository(session)
    rows = await repo.list_whale_deltas(limit=limit, symbol=symbol)
    return {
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
            for d in rows
        ],
        "note": "" if rows else "Belum ada event perubahan posisi whale.",
    }
