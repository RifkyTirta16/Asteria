"""M6 research hypothesis. Only closed hourly candles enter this calculation."""

from __future__ import annotations

from collections.abc import Sequence
from statistics import median
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import Candle


class RegimePolicy(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, frozen=True)

    version: Literal["volume_range_v1"] = "volume_range_v1"
    reference_hours: int = 24
    min_turnover_ratio: float = 0.25
    max_true_range_ratio: float = 3.0


POLICY: Final = RegimePolicy()
# Previous close for the first reference bar, reference bars, then the decision bar.
REQUIRED_BARS: Final = POLICY.reference_hours + 2


def valid_ohlc(bar: Candle) -> bool:
    return 0 < bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high


def _relative_true_range(previous: Candle, current: Candle) -> float:
    return (max(current.high, previous.close) - min(current.low, previous.close)) / previous.close


def entry_veto(closed: Sequence[Candle]) -> str | None:
    """Return an entry veto only. The current bar is never part of either median."""
    bars = closed[-REQUIRED_BARS:]
    if len(bars) < REQUIRED_BARS or any(
        b.timestamp_ms - a.timestamp_ms != TIMEFRAME_INTERVAL_MS["1h"] for a, b in zip(bars, bars[1:])
    ):
        return "insufficient_history"
    if not all(map(valid_ohlc, bars)):
        return "invalid_prices"

    ref_turnover = median(c.volume * c.close for c in bars[1:-1])
    ref_range = median(_relative_true_range(a, b) for a, b in zip(bars, bars[1:-1]))
    if ref_turnover <= 0 or ref_range <= 0:
        return "insufficient_history"

    current = bars[-1]
    thin = current.volume * current.close < POLICY.min_turnover_ratio * ref_turnover
    spike = _relative_true_range(bars[-2], current) >= POLICY.max_true_range_ratio * ref_range
    if thin and spike:
        return "thin_and_spike"
    if thin:
        return "thin_volume"
    if spike:
        return "volatility_spike"
    return None
