"""Real historical Hyperliquid OHLCV candle and hourly funding-rate loader for backtesting.

Strictly read-only (`POST /info` `candleSnapshot` and `fundingHistory`). Paginates cleanly
across multi-week/multi-month ranges with zero fake/synthetic fallback data.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

import httpx

from custom.data.hyperliquid import (
    DEFAULT_TIMEFRAMES,
    TIMEFRAME_INTERVAL_MS,
    HyperliquidAPIError,
    TimeframeLiteral,
    parse_candles,
    post_info,
)
from custom.data.schemas import Candle, FundingHistoryPoint

_HYPERLIQUID_FUNDING_PAGE_LIMIT = 500
_ONE_HOUR_MS = 60 * 60 * 1000
_ONE_DAY_MS = 24 * _ONE_HOUR_MS


def _parse_required_float(value: Any, field_name: str) -> float:
    if value is None or value == "":
        raise HyperliquidAPIError(f"Missing required float field '{field_name}'")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise HyperliquidAPIError(f"Invalid float for field '{field_name}': {value!r}") from exc
    if not math.isfinite(parsed):
        raise HyperliquidAPIError(f"Non-finite float for field '{field_name}': {value!r}")
    return parsed


def _parse_optional_float(value: Any, field_name: str) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise HyperliquidAPIError(f"Invalid float for field '{field_name}': {value!r}") from exc
    if not math.isfinite(parsed):
        raise HyperliquidAPIError(f"Non-finite float for field '{field_name}': {value!r}")
    return parsed


# ---------------------------------------------------------------------------
# Pure Parsers (No Network I/O)
# ---------------------------------------------------------------------------


def parse_funding_history(raw_json: Any, symbol: str) -> list[FundingHistoryPoint]:
    """Parse Hyperliquid `fundingHistory` JSON into sorted, deduplicated `FundingHistoryPoint`s."""
    if not isinstance(raw_json, list):
        raise HyperliquidAPIError("Malformed fundingHistory payload: expected a list")

    fallback_sym = symbol.strip().upper()
    if not fallback_sym:
        raise ValueError("symbol must be non-empty")

    by_ts: dict[int, FundingHistoryPoint] = {}
    for idx, item in enumerate(raw_json):
        if not isinstance(item, dict):
            raise HyperliquidAPIError(f"Malformed fundingHistory[{idx}]: expected object")
        raw_time = item.get("time")
        if raw_time is None:
            raise HyperliquidAPIError(f"Missing 'time' in fundingHistory[{idx}]")
        try:
            ts_ms = int(raw_time)
        except (TypeError, ValueError) as exc:
            raise HyperliquidAPIError(
                f"Invalid 'time' in fundingHistory[{idx}]: {raw_time!r}"
            ) from exc

        coin = str(item.get("coin") or fallback_sym).strip().upper()
        funding_rate = _parse_required_float(
            item.get("fundingRate"), f"fundingHistory[{idx}].fundingRate"
        )
        premium = _parse_optional_float(item.get("premium"), f"fundingHistory[{idx}].premium")

        by_ts[ts_ms] = FundingHistoryPoint(
            symbol=coin,
            timestamp_ms=ts_ms,
            funding_rate_hourly=funding_rate,
            premium=premium,
        )

    return [by_ts[ts] for ts in sorted(by_ts)]


# ---------------------------------------------------------------------------
# Paginated Live Fetchers
# ---------------------------------------------------------------------------


def fetch_historical_candles(
    symbol: str,
    timeframe: TimeframeLiteral,
    *,
    start_time_ms: int,
    end_time_ms: int,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
    max_candles_per_request: int = 4000,
) -> list[Candle]:
    """Fetch paginated historical OHLCV candles from Hyperliquid `candleSnapshot`.

    Strictly returns candles within `[start_time_ms, end_time_ms]`, sorted ascending
    by `timestamp_ms` and deduplicated.
    """
    clean_symbol = symbol.strip().upper()
    if not clean_symbol:
        raise ValueError("symbol must be non-empty")
    if timeframe not in TIMEFRAME_INTERVAL_MS:
        raise ValueError(
            f"Unsupported timeframe '{timeframe}'. Expected one of {tuple(TIMEFRAME_INTERVAL_MS)}"
        )
    if start_time_ms < 0 or end_time_ms < start_time_ms:
        raise ValueError(
            f"Invalid time range: start_time_ms={start_time_ms}, end_time_ms={end_time_ms}"
        )
    if max_candles_per_request < 1:
        raise ValueError("max_candles_per_request must be >= 1")

    interval_ms = TIMEFRAME_INTERVAL_MS[timeframe]
    chunk_span_ms = max_candles_per_request * interval_ms

    owns_client = client is None
    active_client = client if client is not None else httpx.Client(timeout=timeout)
    by_ts: dict[int, Candle] = {}

    try:
        cursor = start_time_ms
        max_pages = 500
        for _ in range(max_pages):
            if cursor > end_time_ms:
                break
            chunk_end = min(cursor + chunk_span_ms, end_time_ms)
            raw = post_info(
                {
                    "type": "candleSnapshot",
                    "req": {
                        "coin": clean_symbol,
                        "interval": timeframe,
                        "startTime": cursor,
                        "endTime": chunk_end,
                    },
                },
                client=active_client,
                timeout=timeout,
            )
            batch = parse_candles(raw)
            if not batch:
                cursor = chunk_end + 1
                continue

            for candle in batch:
                if start_time_ms <= candle.timestamp_ms <= end_time_ms:
                    by_ts[candle.timestamp_ms] = candle

            last_ts = batch[-1].timestamp_ms
            next_cursor = last_ts + interval_ms
            if next_cursor <= cursor:
                cursor = chunk_end + 1
            elif last_ts < chunk_end - interval_ms and len(batch) >= max_candles_per_request:
                cursor = next_cursor
            else:
                cursor = max(next_cursor, chunk_end + 1)

        return [by_ts[ts] for ts in sorted(by_ts)]
    finally:
        if owns_client:
            active_client.close()


def fetch_historical_funding(
    symbol: str,
    *,
    start_time_ms: int,
    end_time_ms: int,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> list[FundingHistoryPoint]:
    """Fetch paginated hourly historical funding rates from Hyperliquid `fundingHistory`.

    Hyperliquid caps `fundingHistory` at 500 entries per response (~20.8 days); this
    function paginates forward cleanly across arbitrary multi-week/multi-month ranges.
    """
    clean_symbol = symbol.strip().upper()
    if not clean_symbol:
        raise ValueError("symbol must be non-empty")
    if start_time_ms < 0 or end_time_ms < start_time_ms:
        raise ValueError(
            f"Invalid time range: start_time_ms={start_time_ms}, end_time_ms={end_time_ms}"
        )

    owns_client = client is None
    active_client = client if client is not None else httpx.Client(timeout=timeout)
    by_ts: dict[int, FundingHistoryPoint] = {}

    try:
        cursor = start_time_ms
        max_pages = 500
        for _ in range(max_pages):
            if cursor > end_time_ms:
                break
            raw = post_info(
                {
                    "type": "fundingHistory",
                    "coin": clean_symbol,
                    "startTime": cursor,
                    "endTime": end_time_ms,
                },
                client=active_client,
                timeout=timeout,
            )
            batch = parse_funding_history(raw, clean_symbol)
            if not batch:
                break

            for point in batch:
                if start_time_ms <= point.timestamp_ms <= end_time_ms:
                    by_ts[point.timestamp_ms] = point

            last_ts = batch[-1].timestamp_ms
            if last_ts < cursor:
                break
            if (
                len(batch) < _HYPERLIQUID_FUNDING_PAGE_LIMIT
                and last_ts >= end_time_ms - _ONE_HOUR_MS
            ):
                break
            next_cursor = last_ts + 1
            if next_cursor > end_time_ms:
                break
            cursor = next_cursor

        return [by_ts[ts] for ts in sorted(by_ts)]
    finally:
        if owns_client:
            active_client.close()


def fetch_backtest_dataset(
    symbols: Sequence[str],
    *,
    days: int = 14,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_TIMEFRAMES,
    end_time_utc: Optional[datetime] = None,
    warmup_higher_tf_bars: int = 60,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> dict[str, dict[str, Any]]:
    """Fetch a complete historical multi-TF candle + hourly funding dataset for backtesting.

    Returns `{SYMBOL: {"candles": {"15m": [...], "1h": [...], "4h": [...]}, "funding": [...]}}`.

    Notes:
    - Excludes currently forming (unclosed) candles (`timestamp_ms + interval_ms > end_ms`).
    - For higher timeframes (`"4h"`), prepends `warmup_higher_tf_bars` strictly historical
      past candles before `start_ms` so 4h EMA-50 & ATR-14 are mathematically valid from
      the start of the `1h` evaluation window without any lookahead bias.
    """
    cleaned_symbols = [s.strip().upper() for s in symbols if s and s.strip()]
    if not cleaned_symbols:
        raise ValueError("symbols must contain at least one non-empty ticker")
    if days < 1:
        raise ValueError(f"days must be >= 1, got {days}")
    if warmup_higher_tf_bars < 0:
        raise ValueError("warmup_higher_tf_bars must be >= 0")

    ref_end = end_time_utc if end_time_utc is not None else datetime.now(timezone.utc)
    if ref_end.tzinfo is None:
        ref_end = ref_end.replace(tzinfo=timezone.utc)
    else:
        ref_end = ref_end.astimezone(timezone.utc)

    end_ms = int(ref_end.timestamp() * 1000)
    start_ms = end_ms - (days * _ONE_DAY_MS)

    owns_client = client is None
    active_client = client if client is not None else httpx.Client(timeout=timeout)
    dataset: dict[str, dict[str, Any]] = {}

    try:
        for sym_idx, sym in enumerate(dict.fromkeys(cleaned_symbols)):
            if owns_client and sym_idx > 0:
                # Polite spacing between symbols on the real network to avoid burst HTTP 429.
                time.sleep(0.08)
            candles_by_tf: dict[str, list[Candle]] = {}
            for tf in timeframes:
                if tf not in TIMEFRAME_INTERVAL_MS:
                    raise ValueError(f"Unsupported timeframe '{tf}'")
                interval_ms = TIMEFRAME_INTERVAL_MS[tf]
                tf_start_ms = start_ms
                if interval_ms > _ONE_HOUR_MS and warmup_higher_tf_bars > 0:
                    tf_start_ms = max(0, start_ms - (warmup_higher_tf_bars * interval_ms))

                raw_candles = fetch_historical_candles(
                    sym,
                    tf,
                    start_time_ms=tf_start_ms,
                    end_time_ms=end_ms,
                    client=active_client,
                    timeout=timeout,
                )
                # Keep strictly closed bars (candle close time <= end_ms).
                closed_candles = [
                    c for c in raw_candles if c.timestamp_ms + interval_ms <= end_ms
                ]
                candles_by_tf[tf] = closed_candles

            funding = fetch_historical_funding(
                sym,
                start_time_ms=start_ms,
                end_time_ms=end_ms,
                client=active_client,
                timeout=timeout,
            )

            dataset[sym] = {
                "candles": candles_by_tf,
                "funding": funding,
            }

        return dataset
    finally:
        if owns_client:
            active_client.close()


__all__ = [
    "fetch_backtest_dataset",
    "fetch_historical_candles",
    "fetch_historical_funding",
    "parse_funding_history",
]
