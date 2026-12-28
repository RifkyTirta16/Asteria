"""Read-only live market data connector and pure technical indicator math for Hyperliquid.

Uses ONLY Hyperliquid's public `/info` endpoint (`https://api.hyperliquid.xyz/info`).
Never accesses private keys, signing, or order-execution endpoints.
"""

from __future__ import annotations

import math
import time
from typing import Any, Literal, Optional, Sequence

import httpx

from custom.data.schemas import (
    Candle,
    OrderbookSummary,
    PerpMarketData,
    RegimeLiteral,
    TimeframeIndicators,
)

HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"

TimeframeLiteral = Literal["1m", "5m", "15m", "1h", "4h", "1d"]

DEFAULT_TIMEFRAMES: tuple[TimeframeLiteral, ...] = ("15m", "1h", "4h")

TIMEFRAME_INTERVAL_MS: dict[TimeframeLiteral, int] = {
    "1m": 60 * 1000,
    "5m": 5 * 60 * 1000,
    "15m": 15 * 60 * 1000,
    "1h": 60 * 60 * 1000,
    "4h": 4 * 60 * 60 * 1000,
    "1d": 24 * 60 * 60 * 1000,
}

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class HyperliquidAPIError(RuntimeError):
    """Raised when a Hyperliquid public `/info` request or response parsing fails."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        request_type: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.request_type = request_type


def _parse_required_float(value: Any, field_name: str) -> float:
    """Parse a required finite float from an API field."""
    if value is None or value == "":
        raise HyperliquidAPIError(f"Missing required numeric field '{field_name}'")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise HyperliquidAPIError(f"Invalid float for field '{field_name}': {value!r}") from exc
    if not math.isfinite(parsed):
        raise HyperliquidAPIError(f"Non-finite float for field '{field_name}': {value!r}")
    return parsed


def _parse_optional_float(value: Any, field_name: str) -> Optional[float]:
    """Parse an optional finite float from an API field (None/empty -> None)."""
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise HyperliquidAPIError(f"Invalid float for field '{field_name}': {value!r}") from exc
    if not math.isfinite(parsed):
        raise HyperliquidAPIError(f"Non-finite float for field '{field_name}': {value!r}")
    return parsed


def post_info(
    payload: dict[str, Any],
    *,
    client: Optional[httpx.Client] = None,
    url: str = HYPERLIQUID_INFO_URL,
    timeout: float = 15.0,
    max_retries: int = 3,
    backoff_base: float = 0.5,
) -> Any:
    """Send a read-only POST request to Hyperliquid's `/info` API with retry/backoff."""
    req_type = str(payload.get("type", "unknown"))
    owns_client = client is None
    active_client = client if client is not None else httpx.Client(timeout=timeout)
    last_error: Optional[Exception] = None

    try:
        for attempt in range(max_retries + 1):
            try:
                response = active_client.post(url, json=payload, timeout=timeout)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt < max_retries:
                    time.sleep(backoff_base * (2**attempt))
                    continue
                raise HyperliquidAPIError(
                    f"Hyperliquid /info ({req_type}) network error after {max_retries + 1} attempts: {exc}",
                    request_type=req_type,
                ) from exc

            if response.status_code in _RETRYABLE_STATUS_CODES:
                last_error = HyperliquidAPIError(
                    f"Hyperliquid /info ({req_type}) HTTP {response.status_code}: {response.text[:200]}",
                    status_code=response.status_code,
                    request_type=req_type,
                )
                if attempt < max_retries:
                    retry_after = response.headers.get("Retry-After")
                    delay = backoff_base * (2**attempt)
                    if response.status_code == 429 and retry_after is None and backoff_base >= 0.5:
                        # Live Hyperliquid burst limiter: wait 1.5s, 3.0s, 6.0s instead of 0.5s, 1s, 2s.
                        delay = max(delay, 1.5 * (2**attempt))
                    if retry_after is not None:
                        try:
                            delay = min(max(float(retry_after), 0.1), 10.0)
                        except ValueError:
                            delay = backoff_base * (2**attempt)
                    time.sleep(delay)
                    continue
                raise last_error

            if response.status_code >= 400:
                raise HyperliquidAPIError(
                    f"Hyperliquid /info ({req_type}) HTTP {response.status_code}: {response.text[:200]}",
                    status_code=response.status_code,
                    request_type=req_type,
                )

            try:
                return response.json()
            except ValueError as exc:
                raise HyperliquidAPIError(
                    f"Hyperliquid /info ({req_type}) returned invalid JSON: {response.text[:200]}",
                    status_code=response.status_code,
                    request_type=req_type,
                ) from exc

        raise HyperliquidAPIError(
            f"Hyperliquid /info ({req_type}) failed: {last_error}",
            request_type=req_type,
        )
    finally:
        if owns_client:
            active_client.close()


# ---------------------------------------------------------------------------
# Pure Parsers & Technical Indicator Math (No Network I/O)
# ---------------------------------------------------------------------------


def parse_meta_and_asset_ctxs(
    raw_json: Any,
    symbols: Sequence[str],
) -> dict[str, dict[str, Any]]:
    """Parse Hyperliquid `metaAndAssetCtxs` payload for the requested symbols.

    Returns a mapping `{SYMBOL: {...}}` containing mark/oracle/mid prices,
    hourly & annualized funding rate, open interest (coins & USD), 24h notional
    volume, previous day price, and 24h percentage change.
    """
    if not isinstance(raw_json, (list, tuple)) or len(raw_json) < 2:
        raise HyperliquidAPIError(
            "Malformed metaAndAssetCtxs payload: expected 2-element list [meta, assetCtxs]"
        )

    meta, asset_ctxs = raw_json[0], raw_json[1]
    if not isinstance(meta, dict) or not isinstance(meta.get("universe"), list):
        raise HyperliquidAPIError("Malformed metaAndAssetCtxs payload: missing meta.universe list")
    if not isinstance(asset_ctxs, list):
        raise HyperliquidAPIError("Malformed metaAndAssetCtxs payload: assetCtxs is not a list")

    universe = meta["universe"]
    if len(universe) != len(asset_ctxs):
        raise HyperliquidAPIError(
            f"Malformed metaAndAssetCtxs payload: universe length ({len(universe)}) != "
            f"assetCtxs length ({len(asset_ctxs)})"
        )

    ctx_by_symbol: dict[str, dict[str, Any]] = {}
    for entry, ctx in zip(universe, asset_ctxs):
        if isinstance(entry, dict) and isinstance(ctx, dict) and "name" in entry:
            ctx_by_symbol[str(entry["name"]).upper()] = ctx

    parsed: dict[str, dict[str, Any]] = {}
    for raw_sym in symbols:
        sym = raw_sym.strip().upper()
        if not sym:
            continue
        ctx = ctx_by_symbol.get(sym)
        if ctx is None:
            raise HyperliquidAPIError(
                f"Symbol '{sym}' not found in Hyperliquid metaAndAssetCtxs universe",
                request_type="metaAndAssetCtxs",
            )

        mark_price = _parse_required_float(ctx.get("markPx"), f"{sym}.markPx")
        if mark_price <= 0:
            raise HyperliquidAPIError(f"Non-positive markPx for {sym}: {mark_price}")

        oracle_price = _parse_optional_float(ctx.get("oraclePx"), f"{sym}.oraclePx")
        mid_price = _parse_optional_float(ctx.get("midPx"), f"{sym}.midPx")
        funding_hourly = _parse_required_float(ctx.get("funding"), f"{sym}.funding")
        funding_annualized_pct = funding_hourly * 24.0 * 365.0 * 100.0

        oi_coins = _parse_required_float(ctx.get("openInterest"), f"{sym}.openInterest")
        if oi_coins < 0:
            raise HyperliquidAPIError(f"Negative openInterest for {sym}: {oi_coins}")
        oi_usd = oi_coins * mark_price

        volume_24h_usd = _parse_required_float(ctx.get("dayNtlVlm"), f"{sym}.dayNtlVlm")
        if volume_24h_usd < 0:
            raise HyperliquidAPIError(f"Negative dayNtlVlm for {sym}: {volume_24h_usd}")

        prev_day_price = _parse_optional_float(ctx.get("prevDayPx"), f"{sym}.prevDayPx")
        change_24h_pct: Optional[float] = None
        if prev_day_price is not None and prev_day_price > 0:
            change_24h_pct = ((mark_price - prev_day_price) / prev_day_price) * 100.0

        parsed[sym] = {
            "symbol": sym,
            "mark_price": mark_price,
            "oracle_price": oracle_price,
            "mid_price": mid_price,
            "funding_rate_hourly": funding_hourly,
            "funding_rate_annualized_pct": funding_annualized_pct,
            "open_interest_coins": oi_coins,
            "open_interest_usd": oi_usd,
            "volume_24h_usd": volume_24h_usd,
            "prev_day_price": prev_day_price,
            "change_24h_pct": change_24h_pct,
        }

    return parsed


def parse_l2_book(raw_json: Any, *, top_n: int = 10) -> OrderbookSummary:
    """Parse Hyperliquid `l2Book` response into an `OrderbookSummary`."""
    if top_n < 1:
        raise ValueError("top_n must be >= 1")
    if not isinstance(raw_json, dict) or not isinstance(raw_json.get("levels"), list):
        raise HyperliquidAPIError("Malformed l2Book payload: missing 'levels' list")

    levels_raw = raw_json["levels"]
    if len(levels_raw) < 2 or not isinstance(levels_raw[0], list) or not isinstance(levels_raw[1], list):
        raise HyperliquidAPIError("Malformed l2Book payload: expected levels=[bids, asks]")

    bids_raw = levels_raw[0][:top_n]
    asks_raw = levels_raw[1][:top_n]
    if not bids_raw or not asks_raw:
        raise HyperliquidAPIError("Malformed l2Book payload: empty bids or asks side")

    def _parse_side(side_levels: list[Any], side_name: str) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for idx, level in enumerate(side_levels):
            if not isinstance(level, dict):
                raise HyperliquidAPIError(f"Malformed l2Book {side_name}[{idx}]: expected object")
            px = _parse_required_float(level.get("px"), f"{side_name}[{idx}].px")
            sz = _parse_required_float(level.get("sz"), f"{side_name}[{idx}].sz")
            if px <= 0 or sz < 0:
                raise HyperliquidAPIError(f"Invalid l2Book {side_name}[{idx}] px={px}, sz={sz}")
            out.append((px, sz))
        return out

    bids = _parse_side(bids_raw, "bids")
    asks = _parse_side(asks_raw, "asks")

    best_bid = bids[0][0]
    best_ask = asks[0][0]
    mid_price = (best_bid + best_ask) / 2.0
    spread_bps = ((best_ask - best_bid) / mid_price) * 10_000.0

    bid_notional = sum(px * sz for px, sz in bids)
    ask_notional = sum(px * sz for px, sz in asks)
    total_notional = bid_notional + ask_notional
    if total_notional > 0:
        imbalance = (bid_notional - ask_notional) / total_notional
        imbalance = max(-1.0, min(1.0, imbalance))
    else:
        imbalance = 0.0

    return OrderbookSummary(
        best_bid=best_bid,
        best_ask=best_ask,
        mid_price=mid_price,
        spread_bps=spread_bps,
        bid_notional_top_n=bid_notional,
        ask_notional_top_n=ask_notional,
        imbalance_ratio=imbalance,
        levels=min(len(bids), len(asks)),
    )


def parse_universe_screener(raw_json: Any) -> list[dict[str, Any]]:
    """Parse Hyperliquid `metaAndAssetCtxs` payload for the entire active perp universe.

    Skips delisted contracts or entries missing valid positive prices without failing
    the entire universe snapshot.
    """
    if not isinstance(raw_json, (list, tuple)) or len(raw_json) < 2:
        raise HyperliquidAPIError(
            "Malformed metaAndAssetCtxs payload: expected 2-element list [meta, assetCtxs]"
        )

    meta, asset_ctxs = raw_json[0], raw_json[1]
    if not isinstance(meta, dict) or not isinstance(meta.get("universe"), list):
        raise HyperliquidAPIError("Malformed metaAndAssetCtxs payload: missing meta.universe list")
    if not isinstance(asset_ctxs, list):
        raise HyperliquidAPIError("Malformed metaAndAssetCtxs payload: assetCtxs is not a list")

    universe = meta["universe"]
    if len(universe) != len(asset_ctxs):
        raise HyperliquidAPIError(
            f"Malformed metaAndAssetCtxs payload: universe length ({len(universe)}) != "
            f"assetCtxs length ({len(asset_ctxs)})"
        )

    rows: list[dict[str, Any]] = []
    for entry, ctx in zip(universe, asset_ctxs):
        if not isinstance(entry, dict) or not isinstance(ctx, dict):
            continue
        if entry.get("isDelisted") is True:
            continue
        raw_name = entry.get("name")
        if not raw_name:
            continue
        sym = str(raw_name).strip().upper()
        if not sym:
            continue

        try:
            mark_price = _parse_required_float(ctx.get("markPx"), f"{sym}.markPx")
            if mark_price <= 0.0:
                continue
            oracle_price = _parse_optional_float(ctx.get("oraclePx"), f"{sym}.oraclePx")
            mid_price = _parse_optional_float(ctx.get("midPx"), f"{sym}.midPx")
            funding_hourly = _parse_required_float(ctx.get("funding"), f"{sym}.funding")
            oi_coins = _parse_required_float(ctx.get("openInterest"), f"{sym}.openInterest")
            volume_24h_usd = _parse_required_float(ctx.get("dayNtlVlm"), f"{sym}.dayNtlVlm")
            prev_day_price = _parse_optional_float(ctx.get("prevDayPx"), f"{sym}.prevDayPx")
        except HyperliquidAPIError:
            continue

        if oi_coins < 0.0 or volume_24h_usd < 0.0:
            continue

        oi_usd = oi_coins * mark_price
        funding_annualized_pct = funding_hourly * 24.0 * 365.0 * 100.0
        change_24h_pct: Optional[float] = None
        if prev_day_price is not None and prev_day_price > 0.0:
            change_24h_pct = ((mark_price - prev_day_price) / prev_day_price) * 100.0

        premium_bps: Optional[float] = None
        if oracle_price is not None and oracle_price > 0.0:
            premium_bps = ((mark_price - oracle_price) / oracle_price) * 10_000.0

        raw_max_lev = entry.get("maxLeverage")
        max_leverage: Optional[int] = None
        if isinstance(raw_max_lev, (int, float)) and math.isfinite(float(raw_max_lev)) and raw_max_lev > 0:
            max_leverage = int(raw_max_lev)

        rows.append(
            {
                "symbol": sym,
                "mark_price": mark_price,
                "oracle_price": oracle_price,
                "mid_price": mid_price,
                "prev_day_price": prev_day_price,
                "change_24h_pct": round(change_24h_pct, 4) if change_24h_pct is not None else None,
                "funding_rate_hourly": funding_hourly,
                "funding_rate_annualized_pct": round(funding_annualized_pct, 4),
                "premium_bps": round(premium_bps, 4) if premium_bps is not None else None,
                "open_interest_coins": oi_coins,
                "open_interest_usd": round(oi_usd, 2),
                "volume_24h_usd": round(volume_24h_usd, 2),
                "max_leverage": max_leverage,
            }
        )

    return rows


def parse_l2_book_levels(raw_json: Any, *, top_n: int = 10) -> dict[str, Any]:
    """Parse Hyperliquid `l2Book` into summary metrics plus top-N bid/ask depth ladders."""
    summary = parse_l2_book(raw_json, top_n=top_n)
    levels_raw = raw_json["levels"]
    bids_raw = levels_raw[0][:top_n]
    asks_raw = levels_raw[1][:top_n]

    def _build_ladder(raw_side: list[Any], side_name: str) -> list[dict[str, float]]:
        ladder: list[dict[str, float]] = []
        cum = 0.0
        for idx, lv in enumerate(raw_side):
            px = _parse_required_float(lv.get("px"), f"{side_name}[{idx}].px")
            sz = _parse_required_float(lv.get("sz"), f"{side_name}[{idx}].sz")
            notional = px * sz
            cum += notional
            ladder.append(
                {
                    "price": px,
                    "size": sz,
                    "notional_usd": round(notional, 2),
                    "cum_notional_usd": round(cum, 2),
                }
            )
        return ladder

    return {
        "best_bid": summary.best_bid,
        "best_ask": summary.best_ask,
        "mid_price": summary.mid_price,
        "spread_bps": round(summary.spread_bps, 4),
        "imbalance_ratio": round(summary.imbalance_ratio, 4),
        "bid_depth_usd": round(summary.bid_notional_top_n, 2),
        "ask_depth_usd": round(summary.ask_notional_top_n, 2),
        "levels": summary.levels,
        "bids": _build_ladder(bids_raw, "bids"),
        "asks": _build_ladder(asks_raw, "asks"),
    }


def parse_candles(raw_json: Any) -> list[Candle]:
    """Parse Hyperliquid `candleSnapshot` JSON list into chronologically sorted `Candle` objects."""
    if not isinstance(raw_json, list):
        raise HyperliquidAPIError("Malformed candleSnapshot payload: expected a list")

    by_ts: dict[int, Candle] = {}
    for idx, item in enumerate(raw_json):
        if not isinstance(item, dict):
            raise HyperliquidAPIError(f"Malformed candle[{idx}]: expected object")
        raw_t = item.get("t")
        if raw_t is None:
            raise HyperliquidAPIError(f"Missing timestamp 't' in candle[{idx}]")
        try:
            ts_ms = int(raw_t)
        except (TypeError, ValueError) as exc:
            raise HyperliquidAPIError(f"Invalid timestamp 't' in candle[{idx}]: {raw_t!r}") from exc

        candle = Candle(
            timestamp_ms=ts_ms,
            open=_parse_required_float(item.get("o"), f"candle[{idx}].o"),
            high=_parse_required_float(item.get("h"), f"candle[{idx}].h"),
            low=_parse_required_float(item.get("l"), f"candle[{idx}].l"),
            close=_parse_required_float(item.get("c"), f"candle[{idx}].c"),
            volume=_parse_required_float(item.get("v"), f"candle[{idx}].v"),
        )
        by_ts[ts_ms] = candle

    return [by_ts[ts] for ts in sorted(by_ts)]


def compute_ema(values: Sequence[float], period: int) -> Optional[float]:
    """Compute standard SMA-seeded Exponential Moving Average (pure Python).

    Returns `None` if `len(values) < period`.
    """
    if period <= 0:
        raise ValueError("EMA period must be > 0")
    if len(values) < period:
        return None

    ema = sum(values[:period]) / period
    alpha = 2.0 / (period + 1.0)
    for val in values[period:]:
        ema = (val - ema) * alpha + ema
    return ema


def compute_wilder_atr(candles: Sequence[Candle], period: int = 14) -> Optional[float]:
    """Compute Wilder's Average True Range (ATR) in pure Python.

    Requires at least `period + 1` candles because True Range uses the prior bar's close:
      TR[i] = max(high[i] - low[i], abs(high[i] - close[i-1]), abs(low[i] - close[i-1]))
    Initial ATR is the simple average of the first `period` True Ranges, followed by
    Wilder smoothing: `atr = (atr * (period - 1) + tr) / period`.
    """
    if period <= 0:
        raise ValueError("ATR period must be > 0")
    if len(candles) < period + 1:
        return None

    true_ranges: list[float] = []
    for i in range(1, len(candles)):
        curr = candles[i]
        prev_close = candles[i - 1].close
        tr = max(
            curr.high - curr.low,
            abs(curr.high - prev_close),
            abs(curr.low - prev_close),
        )
        true_ranges.append(tr)

    atr = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        atr = ((atr * (period - 1)) + tr) / period
    return atr


def compute_wilder_adx(
    candles: Sequence[Candle], period: int = 14
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Compute Wilder's ADX, +DI, and -DI in pure Python.

    Requires at least `2 * period` candles (`28` for `period=14`) so that `period`
    initial DX values exist to seed ADX. Returns `(adx, plus_di, minus_di)`, or
    `(None, None, None)` if insufficient bars.
    """
    if period <= 0:
        raise ValueError("ADX period must be > 0")
    if len(candles) < 2 * period:
        return None, None, None

    true_ranges: list[float] = []
    plus_dms: list[float] = []
    minus_dms: list[float] = []
    for i in range(1, len(candles)):
        curr = candles[i]
        prev = candles[i - 1]
        tr = max(
            curr.high - curr.low,
            abs(curr.high - prev.close),
            abs(curr.low - prev.close),
        )
        up_move = curr.high - prev.high
        down_move = prev.low - curr.low
        pdm = up_move if (up_move > down_move and up_move > 0.0) else 0.0
        mdm = down_move if (down_move > up_move and down_move > 0.0) else 0.0
        true_ranges.append(tr)
        plus_dms.append(pdm)
        minus_dms.append(mdm)

    sm_tr = sum(true_ranges[:period])
    sm_pdm = sum(plus_dms[:period])
    sm_mdm = sum(minus_dms[:period])

    def _di_dx(s_tr: float, s_pdm: float, s_mdm: float) -> tuple[float, float, float]:
        if s_tr <= 0.0:
            return 0.0, 0.0, 0.0
        pdi = min(100.0, max(0.0, 100.0 * s_pdm / s_tr))
        mdi = min(100.0, max(0.0, 100.0 * s_mdm / s_tr))
        denom = pdi + mdi
        dx = min(100.0, max(0.0, 100.0 * abs(pdi - mdi) / denom)) if denom > 0.0 else 0.0
        return pdi, mdi, dx

    last_pdi, last_mdi, first_dx = _di_dx(sm_tr, sm_pdm, sm_mdm)
    dx_values: list[float] = [first_dx]

    for idx in range(period, len(true_ranges)):
        sm_tr = sm_tr - (sm_tr / period) + true_ranges[idx]
        sm_pdm = sm_pdm - (sm_pdm / period) + plus_dms[idx]
        sm_mdm = sm_mdm - (sm_mdm / period) + minus_dms[idx]
        last_pdi, last_mdi, dx = _di_dx(sm_tr, sm_pdm, sm_mdm)
        dx_values.append(dx)

    if len(dx_values) < period:
        return None, None, None

    adx = sum(dx_values[:period]) / period
    for dx in dx_values[period:]:
        adx = ((adx * (period - 1)) + dx) / period

    adx = min(100.0, max(0.0, adx))
    last_pdi = min(100.0, max(0.0, last_pdi))
    last_mdi = min(100.0, max(0.0, last_mdi))
    return adx, last_pdi, last_mdi


def compute_efficiency_ratio(closes: Sequence[float], period: int = 20) -> Optional[float]:
    """Compute Kaufman's Efficiency Ratio (ER) over `period` bars in `[0.0, 1.0]`.

    Returns `None` when `len(closes) < period + 1`.
    """
    if period <= 0:
        raise ValueError("Efficiency ratio period must be > 0")
    if len(closes) < period + 1:
        return None

    net_change = abs(closes[-1] - closes[-1 - period])
    start = len(closes) - period
    path_length = sum(abs(closes[k] - closes[k - 1]) for k in range(start, len(closes)))
    if path_length <= 0.0:
        return 0.0
    return min(1.0, max(0.0, net_change / path_length))


def classify_market_regime(
    adx_14: Optional[float],
    efficiency_ratio_20: Optional[float],
) -> RegimeLiteral:
    """Classify market regime deterministically from Wilder ADX-14 and Kaufman ER-20."""
    if adx_14 is None or efficiency_ratio_20 is None:
        return "unknown"
    if adx_14 >= 22.0 and efficiency_ratio_20 >= 0.28:
        return "trending"
    if adx_14 < 18.0 or efficiency_ratio_20 < 0.20:
        return "ranging"
    return "volatile_chop"


def detect_recent_swings(
    candles: Sequence[Candle],
    *,
    lookback: int = 20,
) -> tuple[Optional[float], Optional[float]]:
    """Return `(recent_swing_high, recent_swing_low)` over the last `lookback` candles."""
    if not candles:
        return None, None
    window = candles[-lookback:] if lookback > 0 else candles
    swing_high = max(c.high for c in window)
    swing_low = min(c.low for c in window)
    return swing_high, swing_low


def compute_timeframe_indicators(
    timeframe: TimeframeLiteral,
    candles: Sequence[Candle],
    *,
    swing_lookback: int = 20,
) -> TimeframeIndicators:
    """Compute ATR-14, EMA-20, EMA-50, swing high/low, and trend bias from OHLCV candles."""
    if not candles:
        raise ValueError(f"Cannot compute indicators for timeframe '{timeframe}': empty candles list")

    ordered = sorted(candles, key=lambda c: c.timestamp_ms)
    closes = [c.close for c in ordered]
    last_close = closes[-1]

    atr_14 = compute_wilder_atr(ordered, period=14)
    atr_50 = compute_wilder_atr(ordered, period=50)
    atr_pct = (atr_14 / last_close * 100.0) if (atr_14 is not None and last_close > 0) else None
    atr_expansion_ratio = (
        (atr_14 / atr_50)
        if (atr_14 is not None and atr_50 is not None and atr_50 > 0.0)
        else None
    )
    ema_20 = compute_ema(closes, period=20)
    ema_50 = compute_ema(closes, period=50)
    adx_14, plus_di_14, minus_di_14 = compute_wilder_adx(ordered, period=14)
    efficiency_ratio_20 = compute_efficiency_ratio(closes, period=20)
    regime = classify_market_regime(adx_14, efficiency_ratio_20)

    trend_bias: Literal["bullish", "bearish", "neutral"] = "neutral"
    if ema_20 is not None and ema_50 is not None:
        if last_close > ema_20 > ema_50:
            trend_bias = "bullish"
        elif last_close < ema_20 < ema_50:
            trend_bias = "bearish"

    swing_high, swing_low = detect_recent_swings(ordered, lookback=swing_lookback)

    return TimeframeIndicators(
        timeframe=timeframe,
        candle_count=len(ordered),
        last_close=last_close,
        atr_14=atr_14,
        atr_pct=atr_pct,
        ema_20=ema_20,
        ema_50=ema_50,
        trend_bias=trend_bias,
        adx_14=adx_14,
        plus_di_14=plus_di_14,
        minus_di_14=minus_di_14,
        efficiency_ratio_20=efficiency_ratio_20,
        atr_expansion_ratio=atr_expansion_ratio,
        regime=regime,
        recent_swing_high=swing_high,
        recent_swing_low=swing_low,
        candles=list(ordered),
    )


# ---------------------------------------------------------------------------
# Live Fetchers
# ---------------------------------------------------------------------------


def fetch_meta_and_asset_ctxs(
    symbols: Sequence[str],
    *,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> dict[str, dict[str, Any]]:
    """Fetch live `metaAndAssetCtxs` from Hyperliquid and parse requested symbols."""
    raw = post_info({"type": "metaAndAssetCtxs"}, client=client, timeout=timeout)
    return parse_meta_and_asset_ctxs(raw, symbols)


def fetch_universe_screener(
    *,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """Fetch live `metaAndAssetCtxs` from Hyperliquid for the full perpetual universe."""
    raw = post_info({"type": "metaAndAssetCtxs"}, client=client, timeout=timeout)
    return parse_universe_screener(raw)


def fetch_l2_book(
    symbol: str,
    *,
    top_n: int = 10,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> OrderbookSummary:
    """Fetch live L2 orderbook for `symbol` and compute spread/imbalance metrics."""
    raw = post_info(
        {"type": "l2Book", "coin": symbol.strip().upper()},
        client=client,
        timeout=timeout,
    )
    return parse_l2_book(raw, top_n=top_n)


def fetch_l2_book_levels(
    symbol: str,
    *,
    top_n: int = 10,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Fetch live L2 orderbook for `symbol` including top-N bid/ask depth ladders."""
    raw = post_info(
        {"type": "l2Book", "coin": symbol.strip().upper()},
        client=client,
        timeout=timeout,
    )
    return parse_l2_book_levels(raw, top_n=top_n)


def fetch_candles(
    symbol: str,
    timeframe: TimeframeLiteral,
    *,
    lookback_candles: int = 100,
    end_time_ms: Optional[int] = None,
    allow_empty: bool = False,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> list[Candle]:
    """Fetch live historical OHLCV candles from Hyperliquid `candleSnapshot`."""
    if timeframe not in TIMEFRAME_INTERVAL_MS:
        raise ValueError(f"Unsupported timeframe '{timeframe}'. Expected one of {tuple(TIMEFRAME_INTERVAL_MS)}")
    if lookback_candles < 1:
        raise ValueError("lookback_candles must be >= 1")

    end_ms = end_time_ms if end_time_ms is not None else int(time.time() * 1000)
    start_ms = max(0, end_ms - lookback_candles * TIMEFRAME_INTERVAL_MS[timeframe])
    raw = post_info(
        {
            "type": "candleSnapshot",
            "req": {
                "coin": symbol.strip().upper(),
                "interval": timeframe,
                "startTime": start_ms,
                "endTime": end_ms,
            },
        },
        client=client,
        timeout=timeout,
    )
    candles = parse_candles(raw)
    if not candles and not allow_empty:
        raise HyperliquidAPIError(
            f"Hyperliquid returned 0 candles for {symbol.upper()} ({timeframe})",
            request_type="candleSnapshot",
        )
    return candles


def fetch_perp_markets(
    symbols: Sequence[str],
    *,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_TIMEFRAMES,
    lookback_candles: int = 100,
    orderbook_levels: int = 10,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> tuple[dict[str, PerpMarketData], list[str]]:
    """Fetch complete `PerpMarketData` (meta, L2 book, multi-TF indicators) for symbols.

    Returns `(markets_by_symbol, warnings)`. If every requested symbol fails, raises
    `HyperliquidAPIError` so outages never degrade silently into an empty snapshot.
    """
    normalized_symbols = [s.strip().upper() for s in symbols if s.strip()]
    if not normalized_symbols:
        raise ValueError("At least one symbol is required")

    owns_client = client is None
    active_client = client if client is not None else httpx.Client(timeout=timeout)
    warnings: list[str] = []
    markets: dict[str, PerpMarketData] = {}

    try:
        raw_meta = post_info({"type": "metaAndAssetCtxs"}, client=active_client, timeout=timeout)
        meta_by_sym: dict[str, dict[str, Any]] = {}
        for sym in normalized_symbols:
            try:
                parsed_one = parse_meta_and_asset_ctxs(raw_meta, [sym])
                meta_by_sym[sym] = parsed_one[sym]
            except HyperliquidAPIError as exc:
                warnings.append(f"Skipping {sym}: {exc}")

        for sym in normalized_symbols:
            if sym not in meta_by_sym:
                continue
            try:
                orderbook = fetch_l2_book(
                    sym,
                    top_n=orderbook_levels,
                    client=active_client,
                    timeout=timeout,
                )
                tf_map: dict[str, TimeframeIndicators] = {}
                for tf in timeframes:
                    candles = fetch_candles(
                        sym,
                        tf,
                        lookback_candles=lookback_candles,
                        client=active_client,
                        timeout=timeout,
                    )
                    tf_map[tf] = compute_timeframe_indicators(tf, candles)

                meta_fields = meta_by_sym[sym]
                markets[sym] = PerpMarketData(
                    symbol=sym,
                    mark_price=meta_fields["mark_price"],
                    oracle_price=meta_fields["oracle_price"],
                    mid_price=meta_fields["mid_price"],
                    funding_rate_hourly=meta_fields["funding_rate_hourly"],
                    funding_rate_annualized_pct=meta_fields["funding_rate_annualized_pct"],
                    open_interest_coins=meta_fields["open_interest_coins"],
                    open_interest_usd=meta_fields["open_interest_usd"],
                    volume_24h_usd=meta_fields["volume_24h_usd"],
                    prev_day_price=meta_fields["prev_day_price"],
                    change_24h_pct=meta_fields["change_24h_pct"],
                    orderbook=orderbook,
                    timeframes=tf_map,
                )
            except (HyperliquidAPIError, ValueError) as exc:
                warnings.append(f"Failed to fetch full market data for {sym}: {exc}")

        if not markets:
            raise HyperliquidAPIError(
                f"Failed to fetch market data for all requested symbols ({normalized_symbols}): "
                + "; ".join(warnings)
            )
        return markets, warnings
    finally:
        if owns_client:
            active_client.close()


__all__ = [
    "DEFAULT_TIMEFRAMES",
    "HYPERLIQUID_INFO_URL",
    "TIMEFRAME_INTERVAL_MS",
    "HyperliquidAPIError",
    "TimeframeLiteral",
    "classify_market_regime",
    "compute_efficiency_ratio",
    "compute_ema",
    "compute_timeframe_indicators",
    "compute_wilder_adx",
    "compute_wilder_atr",
    "detect_recent_swings",
    "fetch_candles",
    "fetch_l2_book",
    "fetch_l2_book_levels",
    "fetch_meta_and_asset_ctxs",
    "fetch_perp_markets",
    "fetch_universe_screener",
    "parse_candles",
    "parse_l2_book",
    "parse_l2_book_levels",
    "parse_meta_and_asset_ctxs",
    "parse_universe_screener",
    "post_info",
]
