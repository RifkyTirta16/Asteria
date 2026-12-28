"""Synthetic depth and OI for isolated claim and fault-injection tests only."""

from datetime import datetime
from typing import Sequence

from custom.data.hyperliquid import compute_timeframe_indicators
from custom.data.schemas import (
    Candle,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
)
from custom.workers import autonomous_core


def _build_snapshot_from_candles(
    *,
    symbol: str,
    timeframe: str,
    closed_candles: Sequence[Candle],
    candle_close_utc: datetime,
    funding_rate_hourly: float,
    spread_bps: float,
) -> MarketWhaleSnapshot:
    tf = timeframe.strip().lower()
    indicators = compute_timeframe_indicators(tf, list(closed_candles))  # type: ignore[arg-type]
    mark = float(closed_candles[-1].close)
    half_spread = mark * (max(0.1, spread_bps) / 20_000.0)
    ob = OrderbookSummary(
        best_bid=max(1e-9, mark - half_spread),
        best_ask=mark + half_spread,
        mid_price=mark,
        spread_bps=max(0.1, spread_bps),
        bid_notional_top_n=1_000_000.0,
        ask_notional_top_n=1_000_000.0,
        imbalance_ratio=0.0,
        levels=10,
    )
    perp = PerpMarketData(
        symbol=symbol.upper(),
        mark_price=mark,
        oracle_price=mark,
        mid_price=mark,
        funding_rate_hourly=funding_rate_hourly,
        funding_rate_annualized_pct=funding_rate_hourly * 24.0 * 365.0 * 100.0,
        open_interest_coins=1_000.0,
        open_interest_usd=1_000.0 * mark,
        volume_24h_usd=max(1.0, float(closed_candles[-1].volume) * mark),
        orderbook=ob,
        timeframes={tf: indicators},
    )
    return MarketWhaleSnapshot(
        collected_at_utc=candle_close_utc,
        source="autonomous_closed_candle",
        symbols=[symbol.upper()],
        markets={symbol.upper(): perp},
        whales=[],
        onchain_flows=OnChainFlowSummary(
            status="disabled_no_api_key", reason="Deterministic autonomous cycle"
        ),
    )


async def evaluate_fixture_cycle(session, *, candles, **kwargs):
    snapshot = _build_snapshot_from_candles(
        symbol="BTC",
        timeframe="1h",
        closed_candles=candles,
        candle_close_utc=kwargs["now_utc"],
        spread_bps=kwargs.pop("spread_bps", 2),
        funding_rate_hourly=kwargs.pop("funding_rate_hourly", 0),
    )
    return await autonomous_core.evaluate_account_closed_candle(
        session,
        candles=candles,
        snapshot=snapshot,
        **kwargs,
    )
