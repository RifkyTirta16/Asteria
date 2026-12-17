"""Deterministic quantitative analytics (correlation matrix, beta, realized volatility).

All computations operate strictly on real OHLCV candles and market metadata,
enforcing finite-number invariants (no NaN/Inf).
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence

from custom.data.hyperliquid import TimeframeLiteral, compute_timeframe_indicators
from custom.data.schemas import Candle

_BARS_PER_YEAR: dict[str, float] = {
    "15m": 365.0 * 24.0 * 4.0,
    "1h": 365.0 * 24.0,
    "4h": 365.0 * 6.0,
}


def _pearson_corr(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 5 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = 0.0
    vx = 0.0
    vy = 0.0
    for x, y in zip(xs, ys):
        dx = x - mx
        dy = y - my
        cov += dx * dy
        vx += dx * dx
        vy += dy * dy
    denom = math.sqrt(vx * vy)
    if denom <= 1e-18 or not math.isfinite(denom):
        return None
    corr = cov / denom
    if not math.isfinite(corr):
        return None
    return max(-1.0, min(1.0, corr))


def _beta_against(asset_r: Sequence[float], bench_r: Sequence[float]) -> Optional[float]:
    n = len(asset_r)
    if n < 5 or n != len(bench_r):
        return None
    ma = sum(asset_r) / n
    mb = sum(bench_r) / n
    cov = 0.0
    vb = 0.0
    for a, b in zip(asset_r, bench_r):
        cov += (a - ma) * (b - mb)
        vb += (b - mb) ** 2
    if vb <= 1e-18 or not math.isfinite(vb):
        return None
    beta = cov / vb
    if not math.isfinite(beta):
        return None
    return beta


def _std_sample(vals: Sequence[float]) -> Optional[float]:
    n = len(vals)
    if n < 2:
        return None
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / (n - 1)
    if var < 0.0 or not math.isfinite(var):
        return None
    return math.sqrt(var)


def _max_drawdown_pct(closes: Sequence[float]) -> float:
    if len(closes) < 2:
        return 0.0
    peak = closes[0]
    max_dd = 0.0
    for px in closes[1:]:
        if px > peak:
            peak = px
        elif peak > 0.0:
            dd = ((peak - px) / peak) * 100.0
            if dd > max_dd:
                max_dd = dd
    return round(max_dd, 4)


def compute_correlation_and_vol_matrix(
    candles_by_symbol: Mapping[str, Sequence[Candle]],
    screener_by_symbol: Mapping[str, dict[str, Any]],
    *,
    interval: TimeframeLiteral = "1h",
) -> dict[str, Any]:
    """Compute cross-asset Pearson correlation matrix, realized vol, beta vs BTC, and regime stats."""
    symbols = [sym for sym, c in candles_by_symbol.items() if len(c) >= 10]
    bars_per_year = _BARS_PER_YEAR.get(interval, 365.0 * 24.0)

    # Build timestamp -> close map per symbol
    ts_close: dict[str, dict[int, float]] = {}
    for sym in symbols:
        ordered = sorted(candles_by_symbol[sym], key=lambda x: x.timestamp_ms)
        ts_close[sym] = {c.timestamp_ms: c.close for c in ordered if c.close > 0.0}

    # Common timestamps across available symbols for aligned return correlation
    common_ts: list[int] = []
    if symbols:
        common_set = set(ts_close[symbols[0]].keys())
        for sym in symbols[1:]:
            common_set &= set(ts_close[sym].keys())
        common_ts = sorted(common_set)

    aligned_returns: dict[str, list[float]] = {}
    if len(common_ts) >= 6:
        for sym in symbols:
            rets: list[float] = []
            for idx in range(1, len(common_ts)):
                p0 = ts_close[sym][common_ts[idx - 1]]
                p1 = ts_close[sym][common_ts[idx]]
                if p0 > 0.0 and p1 > 0.0:
                    rets.append(math.log(p1 / p0))
            aligned_returns[sym] = rets

    # Pairwise correlation matrix
    matrix: dict[str, dict[str, Optional[float]]] = {}
    for s1 in symbols:
        row: dict[str, Optional[float]] = {}
        r1 = aligned_returns.get(s1, [])
        for s2 in symbols:
            if s1 == s2:
                row[s2] = 1.0
            else:
                corr = _pearson_corr(r1, aligned_returns.get(s2, []))
                row[s2] = round(corr, 4) if corr is not None else None
        matrix[s1] = row

    btc_rets = aligned_returns.get("BTC")

    assets_out: list[dict[str, Any]] = []
    for sym in symbols:
        ordered = sorted(candles_by_symbol[sym], key=lambda x: x.timestamp_ms)
        closes = [c.close for c in ordered if c.close > 0.0]
        ind = compute_timeframe_indicators(interval, ordered)

        log_rets = [
            math.log(closes[i] / closes[i - 1])
            for i in range(1, len(closes))
            if closes[i - 1] > 0.0 and closes[i] > 0.0
        ]
        vol_full = _std_sample(log_rets)
        vol_recent = _std_sample(log_rets[-30:]) if len(log_rets) >= 10 else vol_full
        vol_ann_pct = (
            round(vol_full * math.sqrt(bars_per_year) * 100.0, 2) if vol_full is not None else None
        )
        vol_recent_ann_pct = (
            round(vol_recent * math.sqrt(bars_per_year) * 100.0, 2) if vol_recent is not None else None
        )
        window_ret_pct = (
            round(((closes[-1] - closes[0]) / closes[0]) * 100.0, 2) if len(closes) >= 2 and closes[0] > 0 else 0.0
        )
        window_mdd_pct = _max_drawdown_pct(closes)

        beta_btc: Optional[float] = None
        if sym == "BTC":
            beta_btc = 1.0
        elif btc_rets is not None and sym in aligned_returns:
            b = _beta_against(aligned_returns[sym], btc_rets)
            beta_btc = round(b, 3) if b is not None else None

        meta = screener_by_symbol.get(sym, {})
        assets_out.append(
            {
                "symbol": sym,
                "bars": len(ordered),
                "mark_price": meta.get("mark_price", ind.last_close),
                "change_24h_pct": meta.get("change_24h_pct"),
                "window_return_pct": window_ret_pct,
                "window_max_drawdown_pct": window_mdd_pct,
                "realized_vol_ann_pct": vol_ann_pct,
                "realized_vol_30b_ann_pct": vol_recent_ann_pct,
                "beta_vs_btc": beta_btc,
                "atr_pct": round(ind.atr_pct, 3) if ind.atr_pct is not None else None,
                "adx_14": round(ind.adx_14, 2) if ind.adx_14 is not None else None,
                "efficiency_ratio_20": (
                    round(ind.efficiency_ratio_20, 3) if ind.efficiency_ratio_20 is not None else None
                ),
                "regime": ind.regime,
                "trend_bias": ind.trend_bias,
                "funding_rate_annualized_pct": meta.get("funding_rate_annualized_pct"),
                "open_interest_usd": meta.get("open_interest_usd"),
                "volume_24h_usd": meta.get("volume_24h_usd"),
            }
        )

    return {
        "interval": interval,
        "symbols": symbols,
        "aligned_return_bars": max(0, len(common_ts) - 1),
        "correlation_matrix": matrix,
        "assets": assets_out,
    }


__all__ = ["compute_correlation_and_vol_matrix"]
