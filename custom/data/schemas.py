"""Pydantic v2 data contracts for the Asteria AI & Whale Terminal data layer.

All market, orderbook, technical indicator, Hyperliquid whale positioning, whale
role/delta events, real-time WebSocket tick windows, historical funding points, and
optional Etherscan ETH/ERC-20 exchange-flow models live here so `custom.data`,
`custom.engine`, `custom.cli`, and `custom.tests` share a single validated schema.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

WalletTypeLiteral = Literal[
    "directional_whale",
    "market_maker_vault",
    "allocator_vault",
    "unknown",
]

RegimeLiteral = Literal[
    "trending",
    "ranging",
    "volatile_chop",
    "unknown",
]

WhaleDeltaEventTypeLiteral = Literal[
    "NEW_OPEN",
    "INCREASED",
    "REDUCED",
    "CLOSED",
    "FLIPPED",
]

_NON_DIRECTIONAL_WALLET_TYPES = frozenset({"market_maker_vault", "allocator_vault"})


def _ensure_utc(value: datetime) -> datetime:
    """Normalize datetimes to timezone-aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class _StrictBaseModel(BaseModel):
    """Base model forbidding non-finite floats (NaN/Inf) for strict JSON safety."""

    model_config = ConfigDict(allow_inf_nan=False)


class Candle(_StrictBaseModel):
    """Single OHLCV candlestick bar."""

    timestamp_ms: int = Field(..., ge=0, description="Candle open timestamp in Unix epoch milliseconds.")
    open: float
    high: float
    low: float
    close: float
    volume: float = Field(..., ge=0.0)


class TimeframeIndicators(_StrictBaseModel):
    """Computed trend, volatility, regime, and swing structure indicators for one timeframe."""

    timeframe: Literal["1m", "5m", "15m", "1h", "4h", "1d"]
    candle_count: int = Field(..., ge=0)
    last_close: float
    atr_14: Optional[float] = Field(default=None, ge=0.0)
    atr_pct: Optional[float] = Field(default=None, ge=0.0)
    ema_20: Optional[float] = None
    ema_50: Optional[float] = None
    trend_bias: Literal["bullish", "bearish", "neutral"]
    adx_14: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    plus_di_14: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    minus_di_14: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    efficiency_ratio_20: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    atr_expansion_ratio: Optional[float] = Field(default=None, ge=0.0)
    regime: RegimeLiteral = "unknown"
    recent_swing_high: Optional[float] = None
    recent_swing_low: Optional[float] = None
    candles: list[Candle] = Field(default_factory=list)


class OrderbookSummary(_StrictBaseModel):
    """Top-of-book liquidity, spread, and notional imbalance snapshot."""

    best_bid: float = Field(..., gt=0.0)
    best_ask: float = Field(..., gt=0.0)
    mid_price: float = Field(..., gt=0.0)
    spread_bps: float
    bid_notional_top_n: float = Field(..., ge=0.0)
    ask_notional_top_n: float = Field(..., ge=0.0)
    imbalance_ratio: float = Field(
        ...,
        ge=-1.0,
        le=1.0,
        description="(bid_notional - ask_notional) / (bid_notional + ask_notional) in [-1, 1].",
    )
    levels: int = Field(..., ge=1)


class PerpMarketData(_StrictBaseModel):
    """Complete perpetual futures market snapshot for a single symbol."""

    symbol: str
    mark_price: float = Field(..., gt=0.0)
    oracle_price: Optional[float] = None
    mid_price: Optional[float] = None
    funding_rate_hourly: float
    funding_rate_annualized_pct: float
    open_interest_coins: float = Field(..., ge=0.0)
    open_interest_usd: float = Field(..., ge=0.0)
    volume_24h_usd: float = Field(..., ge=0.0)
    prev_day_price: Optional[float] = None
    change_24h_pct: Optional[float] = None
    orderbook: OrderbookSummary
    timeframes: dict[str, TimeframeIndicators] = Field(default_factory=dict)


class WhalePosition(_StrictBaseModel):
    """Single open perpetual position held by a tracked whale/vault wallet.

    `size_coins` and `notional_usd` are stored as non-negative magnitudes; direction
    is encoded explicitly by `side` ("LONG" or "SHORT").
    """

    wallet: str
    label: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    size_coins: float = Field(..., ge=0.0)
    notional_usd: float = Field(..., ge=0.0)
    entry_price: float = Field(..., ge=0.0)
    liquidation_price: Optional[float] = None
    unrealized_pnl_usd: float
    leverage_value: Optional[float] = None
    leverage_type: Optional[str] = None
    margin_used_usd: Optional[float] = None

    @property
    def pnl_pct_of_notional(self) -> float:
        """Unrealized PnL as a percentage of current position notional (`-5.0` = -5.0%)."""
        if self.notional_usd <= 0.0:
            return 0.0
        return (self.unrealized_pnl_usd / self.notional_usd) * 100.0

    @property
    def is_underwater(self) -> bool:
        """True when the position currently has negative unrealized PnL."""
        return self.unrealized_pnl_usd < 0.0

    @property
    def is_in_profit(self) -> bool:
        """True when the position currently has non-negative unrealized PnL."""
        return self.unrealized_pnl_usd >= 0.0

    @property
    def is_deeply_underwater(self) -> bool:
        """True when unrealized loss is at least 5% of position notional."""
        return self.notional_usd > 0.0 and (self.unrealized_pnl_usd / self.notional_usd) <= -0.05

    def entry_distance_pct(self, mark_price: float) -> Optional[float]:
        """Signed % price move in favor of this position relative to `entry_price`.

        Positive values mean `mark_price` is in favor of the position (in profit);
        negative values mean `mark_price` moved against entry (underwater).
        Returns `None` if `entry_price <= 0` or `mark_price <= 0`.
        """
        if self.entry_price <= 0.0 or mark_price <= 0.0:
            return None
        if self.side == "LONG":
            return ((mark_price - self.entry_price) / self.entry_price) * 100.0
        return ((self.entry_price - mark_price) / self.entry_price) * 100.0


class WhaleWalletSnapshot(_StrictBaseModel):
    """Account margin summary and open perpetual positions for one tracked wallet."""

    wallet: str
    label: str
    wallet_type: WalletTypeLiteral = "unknown"
    account_value_usd: float
    total_notional_usd: float = Field(..., ge=0.0)
    withdrawable_usd: float
    positions: list[WhalePosition] = Field(default_factory=list)
    fetch_error: Optional[str] = None


class WhaleDeltaEvent(_StrictBaseModel):
    """Detected position change for a tracked whale wallet between two snapshots."""

    wallet: str
    label: str
    wallet_type: str
    symbol: str
    event_type: WhaleDeltaEventTypeLiteral
    side: Literal["LONG", "SHORT"]
    prev_notional_usd: float = Field(..., ge=0.0)
    curr_notional_usd: float = Field(..., ge=0.0)
    delta_notional_usd: float
    observed_at_utc: datetime

    @field_validator("observed_at_utc")
    @classmethod
    def _normalize_observed_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class ExchangeFlowEvent(_StrictBaseModel):
    """Single on-chain transfer into or out of a monitored exchange hot wallet."""

    tx_hash: str
    timestamp_utc: datetime
    exchange_label: str
    wallet_address: str
    direction: Literal["INFLOW", "OUTFLOW"]
    asset: str
    amount: float = Field(..., ge=0.0)
    from_address: str
    to_address: str

    @field_validator("timestamp_utc")
    @classmethod
    def _normalize_timestamp(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class OnChainFlowSummary(_StrictBaseModel):
    """Summary of optional Etherscan V2 exchange hot-wallet flows.

    `status` explicitly differentiates live data ("ok") from missing configuration
    ("disabled_no_api_key") or upstream/API errors ("error").
    """

    status: Literal["ok", "disabled_no_api_key", "error"]
    reason: Optional[str] = None
    lookback_hours: int = Field(default=24, ge=1)
    monitored_wallets: int = Field(default=0, ge=0)
    events: list[ExchangeFlowEvent] = Field(default_factory=list)
    net_inflow_eth: Optional[float] = None
    net_inflow_usd_stablecoins: Optional[float] = None


class FundingHistoryPoint(_StrictBaseModel):
    """Single historical hourly funding rate observation for backtesting."""

    symbol: str
    timestamp_ms: int = Field(..., ge=0)
    funding_rate_hourly: float
    premium: Optional[float] = None


class TickPriceWindow(_StrictBaseModel):
    """Intra-interval tick price range captured from a live WebSocket stream."""

    symbol: str
    last_price: float = Field(..., gt=0.0)
    window_low: float = Field(..., gt=0.0)
    window_high: float = Field(..., gt=0.0)
    tick_count: int = Field(..., ge=1)
    last_update_utc: datetime

    @field_validator("last_update_utc")
    @classmethod
    def _normalize_last_update(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class L2BookSnapshotRecord(_StrictBaseModel):
    """A single orderbook L2 snapshot captured from the public WebSocket feed or a REST poll.

    `timestamp_ms` is the frame/candle observation time in epoch milliseconds and is used
    for strict point-in-time (zero-lookahead) queries (`recorded_at_utc <= bar_close_utc`).
    `exchange_time_ms` is the upstream exchange timestamp when available (REST polls may
    not expose it, hence `Optional`).
    """

    symbol: str
    observed_at_utc: datetime
    timestamp_ms: int = Field(..., ge=0, description="Observation time in Unix epoch milliseconds.")
    exchange_time_ms: Optional[int] = Field(default=None, ge=0)
    source: Literal["ws_l2Book", "rest_l2Book"] = "ws_l2Book"
    orderbook: OrderbookSummary

    @field_validator("observed_at_utc")
    @classmethod
    def _normalize_observed_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class MarketWhaleSnapshot(_StrictBaseModel):
    """Top-level unified market, whale positioning, and on-chain flow snapshot."""

    schema_version: str = "1.0.0"
    collected_at_utc: datetime
    source: str = "hyperliquid_public_api"
    symbols: list[str]
    markets: dict[str, PerpMarketData]
    whales: list[WhaleWalletSnapshot]
    whale_deltas: list[WhaleDeltaEvent] = Field(default_factory=list)
    onchain_flows: OnChainFlowSummary
    warnings: list[str] = Field(default_factory=list)

    @field_validator("collected_at_utc")
    @classmethod
    def _normalize_collected_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    def whale_summary_for_symbol(self, symbol: str) -> dict[str, Any]:
        """Aggregate tracked whale exposure and conviction quality for a perpetual symbol.

        Distinguishes:
        - In-profit whale exposure (`unrealized_pnl_usd >= 0`) vs underwater bagholder
          exposure (`unrealized_pnl_usd < 0`).
        - Directional whale exposure (excluding `"market_maker_vault"` and
          `"allocator_vault"` wallets) vs market-maker inventory (`market_maker_net_notional_usd`).
        """
        target = symbol.upper()
        long_notional = 0.0
        short_notional = 0.0
        in_profit_long_notional = 0.0
        underwater_long_notional = 0.0
        in_profit_short_notional = 0.0
        underwater_short_notional = 0.0
        directional_long_notional = 0.0
        directional_short_notional = 0.0
        directional_in_profit_long_notional = 0.0
        directional_in_profit_short_notional = 0.0
        mm_long_notional = 0.0
        mm_short_notional = 0.0
        long_total_upnl = 0.0
        short_total_upnl = 0.0
        long_entry_dist_weighted = 0.0
        long_entry_dist_weight = 0.0
        short_entry_dist_weighted = 0.0
        short_entry_dist_weight = 0.0
        position_count = 0
        wallets_long: list[str] = []
        wallets_short: list[str] = []

        market = self.markets.get(target)
        if market is None:
            for key, candidate in self.markets.items():
                if key.upper() == target:
                    market = candidate
                    break
        mark_price = market.mark_price if market is not None else None

        for whale in self.whales:
            if whale.fetch_error:
                continue
            is_directional = whale.wallet_type not in _NON_DIRECTIONAL_WALLET_TYPES
            is_market_maker = whale.wallet_type == "market_maker_vault"

            for pos in whale.positions:
                if pos.symbol.upper() != target:
                    continue
                position_count += 1
                wallet_id = whale.label or whale.wallet
                dist_pct = pos.entry_distance_pct(mark_price) if mark_price is not None else None

                if pos.side == "LONG":
                    long_notional += pos.notional_usd
                    long_total_upnl += pos.unrealized_pnl_usd
                    if pos.is_underwater:
                        underwater_long_notional += pos.notional_usd
                    else:
                        in_profit_long_notional += pos.notional_usd
                    if is_directional:
                        directional_long_notional += pos.notional_usd
                        if pos.is_in_profit:
                            directional_in_profit_long_notional += pos.notional_usd
                    elif is_market_maker:
                        mm_long_notional += pos.notional_usd
                    if dist_pct is not None and pos.notional_usd > 0.0:
                        long_entry_dist_weighted += dist_pct * pos.notional_usd
                        long_entry_dist_weight += pos.notional_usd
                    if wallet_id not in wallets_long:
                        wallets_long.append(wallet_id)
                elif pos.side == "SHORT":
                    short_notional += pos.notional_usd
                    short_total_upnl += pos.unrealized_pnl_usd
                    if pos.is_underwater:
                        underwater_short_notional += pos.notional_usd
                    else:
                        in_profit_short_notional += pos.notional_usd
                    if is_directional:
                        directional_short_notional += pos.notional_usd
                        if pos.is_in_profit:
                            directional_in_profit_short_notional += pos.notional_usd
                    elif is_market_maker:
                        mm_short_notional += pos.notional_usd
                    if dist_pct is not None and pos.notional_usd > 0.0:
                        short_entry_dist_weighted += dist_pct * pos.notional_usd
                        short_entry_dist_weight += pos.notional_usd
                    if wallet_id not in wallets_short:
                        wallets_short.append(wallet_id)

        healthy_net_notional = in_profit_long_notional - in_profit_short_notional
        directional_healthy_net_notional = (
            directional_in_profit_long_notional - directional_in_profit_short_notional
        )
        market_maker_net_notional = mm_long_notional - mm_short_notional
        net_upnl = long_total_upnl + short_total_upnl

        underwater_long_share = (
            underwater_long_notional / long_notional if long_notional > 0.0 else 0.0
        )
        underwater_short_share = (
            underwater_short_notional / short_notional if short_notional > 0.0 else 0.0
        )

        long_avg_entry_distance_pct = (
            round(long_entry_dist_weighted / long_entry_dist_weight, 4)
            if long_entry_dist_weight > 0.0
            else None
        )
        short_avg_entry_distance_pct = (
            round(short_entry_dist_weighted / short_entry_dist_weight, 4)
            if short_entry_dist_weight > 0.0
            else None
        )

        bagholder_warning = False
        signal_quality: Literal[
            "aligned_in_profit", "underwater_bagholders", "mixed", "neutral"
        ] = "neutral"

        if position_count > 0:
            if long_notional > short_notional:
                dom_notional = long_notional
                dom_underwater_share = underwater_long_share
                dom_total_upnl = long_total_upnl
                healthy_matches_dom = healthy_net_notional > 0.0
            elif short_notional > long_notional:
                dom_notional = short_notional
                dom_underwater_share = underwater_short_share
                dom_total_upnl = short_total_upnl
                healthy_matches_dom = healthy_net_notional < 0.0
            else:
                dom_notional = 0.0
                dom_underwater_share = 0.0
                dom_total_upnl = 0.0
                healthy_matches_dom = False

            if dom_notional > 0.0:
                dom_agg_upnl_ratio = dom_total_upnl / dom_notional
                bagholder_warning = bool(
                    (dom_underwater_share >= 0.60 and dom_total_upnl < 0.0)
                    or (dom_agg_upnl_ratio <= -0.05)
                )

            if bagholder_warning:
                signal_quality = "underwater_bagholders"
            elif dom_notional > 0.0 and healthy_matches_dom and dom_underwater_share < 0.40:
                signal_quality = "aligned_in_profit"
            else:
                signal_quality = "mixed"

        return {
            "long_notional_usd": round(long_notional, 2),
            "short_notional_usd": round(short_notional, 2),
            "net_notional_usd": round(long_notional - short_notional, 2),
            "position_count": position_count,
            "wallets_long": wallets_long,
            "wallets_short": wallets_short,
            "in_profit_long_notional_usd": round(in_profit_long_notional, 2),
            "underwater_long_notional_usd": round(underwater_long_notional, 2),
            "in_profit_short_notional_usd": round(in_profit_short_notional, 2),
            "underwater_short_notional_usd": round(underwater_short_notional, 2),
            "healthy_net_notional_usd": round(healthy_net_notional, 2),
            "directional_long_notional_usd": round(directional_long_notional, 2),
            "directional_short_notional_usd": round(directional_short_notional, 2),
            "directional_in_profit_long_notional_usd": round(
                directional_in_profit_long_notional, 2
            ),
            "directional_in_profit_short_notional_usd": round(
                directional_in_profit_short_notional, 2
            ),
            "directional_healthy_net_notional_usd": round(directional_healthy_net_notional, 2),
            "market_maker_net_notional_usd": round(market_maker_net_notional, 2),
            "long_total_upnl_usd": round(long_total_upnl, 2),
            "short_total_upnl_usd": round(short_total_upnl, 2),
            "net_upnl_usd": round(net_upnl, 2),
            "underwater_long_pct": round(underwater_long_share, 4),
            "underwater_short_pct": round(underwater_short_share, 4),
            "long_avg_entry_distance_pct": long_avg_entry_distance_pct,
            "short_avg_entry_distance_pct": short_avg_entry_distance_pct,
            "bagholder_warning": bagholder_warning,
            "signal_quality": signal_quality,
        }

    def to_json_dict(self) -> dict[str, Any]:
        """Return a JSON-ready Python dictionary representation."""
        return self.model_dump(mode="json")


__all__ = [
    "Candle",
    "ExchangeFlowEvent",
    "FundingHistoryPoint",
    "L2BookSnapshotRecord",
    "MarketWhaleSnapshot",
    "OnChainFlowSummary",
    "OrderbookSummary",
    "PerpMarketData",
    "RegimeLiteral",
    "TickPriceWindow",
    "TimeframeIndicators",
    "WalletTypeLiteral",
    "WhaleDeltaEvent",
    "WhaleDeltaEventTypeLiteral",
    "WhalePosition",
    "WhaleWalletSnapshot",
]
