"""Bounded, read-only web simulations over closed Hyperliquid candles."""
from datetime import datetime, timezone
from typing import Any

from custom.data.historical import fetch_backtest_dataset
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.models import StrategyProfileLiteral


def run_walk_forward(symbol: str, profile: StrategyProfileLiteral, days: int) -> dict[str, Any]:
    end = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    dataset = fetch_backtest_dataset(
        symbols=[symbol], days=days, timeframes=("1h", "4h"), end_time_utc=end
    )
    report = WalkForwardBacktester(strategy_profile=profile).run(dataset, symbols=[symbol])
    return {
        "symbol": symbol,
        "strategy_profile": report.strategy_profile,
        "requested_days": days,
        "timeframes": ["1h", "4h"],
        "train_ratio": report.train_ratio,
        "overall": report.overall.model_dump(mode="json"),
        "out_of_sample": report.out_of_sample.model_dump(mode="json"),
        "buy_and_hold_pct": report.overall.buy_and_hold_return_pct,
        "paper_trading_only": True,
    }
