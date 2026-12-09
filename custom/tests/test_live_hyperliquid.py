"""Live smoke test against Hyperliquid public `/info` API (read-only, zero keys).

Run directly with:
    .venv/bin/pytest custom/tests/test_live_hyperliquid.py -v -s
"""

from __future__ import annotations

import json

import pytest

from custom.data.collector import DEFAULT_SYMBOLS, collect_market_whale_snapshot
from custom.data.historical import fetch_backtest_dataset
from custom.data.schemas import MarketWhaleSnapshot
from custom.data.ws_feed import collect_ws_ticks
from custom.engine.backtester import WalkForwardBacktester


@pytest.mark.live
def test_live_hyperliquid_market_and_whale_snapshot() -> None:
    """Verify real Hyperliquid BTC/ETH/SOL markets + whale watchlist parse cleanly."""
    snapshot = collect_market_whale_snapshot(
        symbols=DEFAULT_SYMBOLS,
        include_etherscan=True,
    )

    assert snapshot.source == "hyperliquid_public_api"
    assert set(snapshot.symbols) == {"BTC", "ETH", "SOL"}

    for sym in ("BTC", "ETH", "SOL"):
        mkt = snapshot.markets[sym]
        assert mkt.mark_price > 0.0, f"{sym} mark_price must be positive"
        assert mkt.open_interest_usd > 0.0, f"{sym} open_interest_usd must be positive"
        assert mkt.volume_24h_usd > 0.0, f"{sym} volume_24h_usd must be positive"

        # Valid orderbook spread
        ob = mkt.orderbook
        assert ob.best_bid > 0.0
        assert ob.best_ask >= ob.best_bid
        assert ob.spread_bps >= 0.0
        assert -1.0 <= ob.imbalance_ratio <= 1.0

        # Non-empty multi-TF candles with valid ATR-14
        for tf in ("15m", "1h", "4h"):
            assert tf in mkt.timeframes, f"Missing {tf} timeframe for {sym}"
            tf_data = mkt.timeframes[tf]
            assert tf_data.candle_count >= 50, f"Expected >=50 candles for {sym} {tf}"
            assert tf_data.last_close > 0.0
            assert tf_data.atr_14 is not None and tf_data.atr_14 > 0.0
            assert tf_data.atr_pct is not None and tf_data.atr_pct > 0.0
            assert tf_data.ema_20 is not None and tf_data.ema_50 is not None
            assert tf_data.recent_swing_high is not None and tf_data.recent_swing_low is not None
            assert tf_data.recent_swing_high >= tf_data.recent_swing_low

    # Whale watchlist fetched without crashing
    assert len(snapshot.whales) >= 1
    successful_whales = [w for w in snapshot.whales if w.fetch_error is None]
    assert len(successful_whales) >= 1, "At least one whale wallet must fetch cleanly"

    # Strict JSON round-trip (rejects NaN / Infinity)
    dumped = snapshot.model_dump_json(indent=2)
    json.loads(dumped, parse_constant=lambda x: (_ for _ in ()).throw(ValueError(f"Non-JSON constant: {x}")))
    restored = MarketWhaleSnapshot.model_validate_json(dumped)
    assert restored.symbols == snapshot.symbols


@pytest.mark.live
def test_live_hyperliquid_websocket_5s_smoke() -> None:
    """Verify real-time Hyperliquid public WebSocket captures live allMids ticks for BTC/ETH/SOL."""
    windows = collect_ws_ticks(DEFAULT_SYMBOLS, duration_seconds=5.0)
    assert set(windows.keys()) == {"BTC", "ETH", "SOL"}
    for sym in ("BTC", "ETH", "SOL"):
        win = windows[sym]
        assert win.tick_count >= 1
        assert win.last_price > 0.0
        assert win.window_low > 0.0
        assert win.window_high >= win.window_low


@pytest.mark.live
def test_live_hyperliquid_historical_and_walk_forward_backtest() -> None:
    """Verify real 7-day Hyperliquid candles + fundingHistory fetch & zero-lookahead backtest."""
    dataset = fetch_backtest_dataset(DEFAULT_SYMBOLS, days=7)
    for sym in ("BTC", "ETH", "SOL"):
        assert len(dataset[sym]["candles"]["1h"]) >= 120
        assert len(dataset[sym]["candles"]["4h"]) >= 80
        assert len(dataset[sym]["candles"]["15m"]) >= 400
        assert len(dataset[sym]["funding"]) >= 120

    bt = WalkForwardBacktester(initial_balance_usd=10_000.0, train_ratio=0.6)
    report = bt.run(dataset, symbols=DEFAULT_SYMBOLS)
    assert report.overall.bars_evaluated > 50
    assert report.in_sample.bars_evaluated + report.out_of_sample.bars_evaluated == report.overall.bars_evaluated
    assert set(report.per_symbol_buy_and_hold_pct.keys()) == {"BTC", "ETH", "SOL"}
    json.loads(
        report.model_dump_json(),
        parse_constant=lambda x: (_ for _ in ()).throw(ValueError(f"Non-JSON constant: {x}")),
    )
