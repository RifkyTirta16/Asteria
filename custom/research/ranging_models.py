"""Walk-forward data provenance, fold metrics and report contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import Field, field_validator

from custom.data.hyperliquid import TimeframeLiteral
from custom.data.schemas import RegimeLiteral
from custom.engine.models import BacktestReport, BacktestSplitMetrics, _ensure_utc, _StrictBaseModel


class ResearchMetadata(_StrictBaseModel):
    report_version: str = "1.0.0"
    generated_at_utc: datetime
    paper_trading_only: Literal[True] = True
    live_execution_hard_disabled: Literal[True] = True
    strategy_logic_modified: Literal[False] = False
    oos_parameter_tuning_performed: Literal[False] = False
    symbols: list[str]
    timeframes: list[TimeframeLiteral]
    requested_days: int = Field(..., ge=1)
    train_ratio: float = Field(..., gt=0.0, lt=1.0)
    initial_balance_usd: float = Field(..., gt=0.0)
    requested_leverage: float = Field(..., ge=1.0)
    slippage_bps: float = Field(..., ge=0.0)
    taker_fee_bps: float = Field(..., ge=0.0)
    trailing_stop_policy: dict[str, bool]

    @field_validator("generated_at_utc")
    @classmethod
    def _norm_gen_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class SymbolDataCoverage(_StrictBaseModel):
    symbol: str
    candles_1h_count: int = Field(..., ge=0)
    candles_1h_first_utc: Optional[datetime] = None
    candles_1h_last_utc: Optional[datetime] = None
    candles_1h_missing_hour_gaps: int = Field(..., ge=0)
    candles_1h_missing_hours_total: int = Field(..., ge=0)
    candles_4h_count: int = Field(..., ge=0)
    candles_4h_first_utc: Optional[datetime] = None
    candles_4h_last_utc: Optional[datetime] = None
    candles_4h_warmup_count: int = Field(..., ge=0)
    funding_count: int = Field(..., ge=0)
    funding_first_utc: Optional[datetime] = None
    funding_last_utc: Optional[datetime] = None

    @field_validator(
        "candles_1h_first_utc",
        "candles_1h_last_utc",
        "candles_4h_first_utc",
        "candles_4h_last_utc",
        "funding_first_utc",
        "funding_last_utc",
    )
    @classmethod
    def _norm_opt_dt(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(value) if value is not None else None


class DatasetProvenance(_StrictBaseModel):
    source: str = "hyperliquid_public_info_rest"
    requested_days: int = Field(..., ge=1)
    timeframes: list[TimeframeLiteral]
    end_time_utc_aligned: datetime
    warmup_1h_bars: int = Field(..., ge=0)
    warmup_4h_bars: int = Field(..., ge=0)
    api_5000_bar_cap_disclosed: dict[str, str]
    zero_fabricated_candles: Literal[True] = True
    eval_start_utc: datetime
    eval_end_utc: datetime
    eval_bars_union: int = Field(..., ge=0)
    eval_bars_common_aligned: int = Field(..., ge=0)
    eval_days_span: float = Field(..., ge=0.0)
    meets_180d_requirement: bool
    per_symbol: dict[str, SymbolDataCoverage]

    @field_validator("end_time_utc_aligned", "eval_start_utc", "eval_end_utc")
    @classmethod
    def _norm_req_dt(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class BarRegimeSummary(_StrictBaseModel):
    bars_evaluated: int = Field(..., ge=0)
    bar_regime_counts: dict[str, int]
    bar_regime_pct: dict[str, float]


class ProfileSignalStats(_StrictBaseModel):
    bars_evaluated: int = Field(..., ge=0)
    skipped_open_position: int = Field(..., ge=0)
    analyst_evaluated_bars: int = Field(..., ge=0)
    signals_long: int = Field(..., ge=0)
    signals_short: int = Field(..., ge=0)
    signals_pass: int = Field(..., ge=0)
    regime_filter_blocked_count: int = Field(..., ge=0)
    skeptic_vetoes: int = Field(..., ge=0)
    risk_gate_rejections: int = Field(..., ge=0)
    cash_buffer_blocked: int = Field(..., ge=0)
    approved_entries: int = Field(..., ge=0)
    analyst_block_reasons: dict[str, int]
    skeptic_veto_reasons: dict[str, int]
    risk_gate_rejection_categories: dict[str, int]
    in_ranging_bars_evaluated: int = Field(..., ge=0)
    in_ranging_skipped_open_position: int = Field(..., ge=0)
    in_ranging_signals_long: int = Field(..., ge=0)
    in_ranging_signals_short: int = Field(..., ge=0)
    in_ranging_signals_pass: int = Field(..., ge=0)
    in_ranging_regime_filter_blocked: int = Field(..., ge=0)
    in_ranging_skeptic_vetoes: int = Field(..., ge=0)
    in_ranging_risk_gate_rejections: int = Field(..., ge=0)
    in_ranging_approved_entries: int = Field(..., ge=0)
    in_ranging_analyst_block_reasons: dict[str, int]
    in_ranging_skeptic_veto_reasons: dict[str, int]


class SymbolRegimeExposure(_StrictBaseModel):
    symbol: str
    overall: BarRegimeSummary
    in_sample: BarRegimeSummary
    out_of_sample: BarRegimeSummary
    profiles: dict[str, ProfileSignalStats]


class RegimeExposureAndBlocks(_StrictBaseModel):
    portfolio_overall: BarRegimeSummary
    portfolio_in_sample: BarRegimeSummary
    portfolio_out_of_sample: BarRegimeSummary
    per_symbol: dict[str, SymbolRegimeExposure]
    portfolio_profiles: dict[str, ProfileSignalStats]


class RegimeTradeBreakdown(_StrictBaseModel):
    bucket: Literal["ranging", "trending", "volatile_chop", "unknown", "non_ranging"]
    total_trades: int = Field(..., ge=0)
    wins: int = Field(..., ge=0)
    losses: int = Field(..., ge=0)
    breakeven: int = Field(..., ge=0)
    win_rate_pct: float = 0.0
    profit_factor: Optional[float] = None
    profit_factor_note: str = "no_closed_trades"
    expectancy_usd: float = 0.0
    gross_pnl_usd: float = 0.0
    net_pnl_usd: float = 0.0
    total_fees_usd: float = 0.0
    total_funding_usd: float = 0.0
    avg_return_on_margin_pct: float = 0.0
    avg_holding_hours: float = 0.0
    close_reasons: dict[str, int]
    realized_curve_max_dd_usd: float = 0.0
    realized_curve_max_dd_pct: float = 0.0
    gross_loss_share_pct: Optional[float] = None


class SymbolPerformanceBreakdown(_StrictBaseModel):
    symbol: str
    total_trades: int = Field(..., ge=0)
    wins: int = Field(..., ge=0)
    losses: int = Field(..., ge=0)
    win_rate_pct: float = 0.0
    profit_factor: Optional[float] = None
    profit_factor_note: str = "no_closed_trades"
    expectancy_usd: float = 0.0
    gross_pnl_usd: float = 0.0
    net_pnl_usd: float = 0.0
    total_fees_usd: float = 0.0
    total_funding_usd: float = 0.0
    return_on_initial_balance_pct: float = 0.0
    buy_and_hold_return_pct: float = 0.0
    excess_vs_symbol_bh_pct: float = 0.0
    by_entry_regime: dict[str, RegimeTradeBreakdown]


class EnrichedTradeRecord(_StrictBaseModel):
    trade_id: str
    position_id: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    size_coins: float = Field(..., gt=0.0)
    entry_price: float = Field(..., gt=0.0)
    entry_fill_price: float = Field(..., gt=0.0)
    exit_price: float = Field(..., gt=0.0)
    exit_fill_price: float = Field(..., gt=0.0)
    stop_loss: float = Field(..., gt=0.0)
    take_profit: float = Field(..., gt=0.0)
    liquidation_price: float = Field(..., gt=0.0)
    leverage: float = Field(..., ge=1.0)
    entry_notional_usd: float = Field(..., gt=0.0)
    exit_notional_usd: float = Field(..., gt=0.0)
    margin_locked_usd: float = Field(..., gt=0.0)
    entry_fee_usd: float = Field(..., ge=0.0)
    exit_fee_usd: float = Field(..., ge=0.0)
    total_fee_usd: float = Field(..., ge=0.0)
    total_funding_usd: float = 0.0
    gross_pnl_usd: float
    realized_pnl_usd: float
    return_on_margin_pct: float
    bankruptcy_capped: bool = False
    close_reason: Literal["STOP_LOSS", "TAKE_PROFIT", "LIQUIDATION", "MANUAL"]
    thesis: str = ""
    opened_at_utc: datetime
    closed_at_utc: datetime
    entry_bar_ts_ms: int = Field(..., ge=0)
    entry_regime_1h: RegimeLiteral = "unknown"
    entry_adx_1h: Optional[float] = None
    entry_er_1h: Optional[float] = None
    entry_trend_bias_1h: Literal["bullish", "bearish", "neutral"] = "neutral"
    entry_atr_pct_1h: Optional[float] = None
    entry_regime_4h: RegimeLiteral = "unknown"
    entry_adx_4h: Optional[float] = None
    entry_trend_bias_4h: Literal["bullish", "bearish", "neutral"] = "neutral"
    entry_score: Optional[float] = None
    exit_regime_1h: RegimeLiteral = "unknown"
    holding_hours: float = Field(..., ge=0.0)
    entry_in_sample: bool
    exit_window: Literal["in_sample", "out_of_sample"]
    crossed_split_boundary: bool

    @field_validator("opened_at_utc", "closed_at_utc")
    @classmethod
    def _norm_trade_times(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class SplitBoundaryDisclosure(_StrictBaseModel):
    split_ts_ms: int = Field(..., ge=0)
    split_utc: datetime
    boundary_rule: str
    crossed_trade_count: int = Field(..., ge=0)
    crossed_trade_ids: list[str]
    crossed_realized_pnl_usd: float = 0.0

    @field_validator("split_utc")
    @classmethod
    def _norm_split_dt(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class BuyAndHoldBenchmark(_StrictBaseModel):
    per_symbol_overall_pct: dict[str, float]
    per_symbol_in_sample_pct: dict[str, float]
    per_symbol_out_of_sample_pct: dict[str, float]
    portfolio_overall_pct: float
    portfolio_in_sample_pct: float
    portfolio_out_of_sample_pct: float


class PrimaryWalkForwardSection(_StrictBaseModel):
    split_timestamp_utc: datetime
    buy_and_hold: BuyAndHoldBenchmark
    profiles: dict[str, BacktestReport]
    boundary_disclosure: dict[str, SplitBoundaryDisclosure]

    @field_validator("split_timestamp_utc")
    @classmethod
    def _norm_split_ts(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class WalkForwardFoldResult(_StrictBaseModel):
    fold_index: int = Field(..., ge=1)
    scheme: Literal["anchored_expanding", "rolling_window"]
    is_start_utc: datetime
    is_end_utc: datetime
    oos_start_utc: datetime
    oos_end_utc: datetime
    is_bars: int = Field(..., ge=1)
    oos_bars: int = Field(..., ge=1)
    oos_ranging_bar_pct: float = 0.0
    oos_trending_bar_pct: float = 0.0
    oos_volatile_chop_bar_pct: float = 0.0
    buy_and_hold_oos_pct: float = 0.0
    per_symbol_oos_bh_pct: dict[str, float]
    regime_filtered_oos: BacktestSplitMetrics
    baseline_legacy_oos: BacktestSplitMetrics
    regime_filtered_oos_ranging_trades: int = Field(..., ge=0)
    regime_filtered_oos_ranging_pnl_usd: float = 0.0
    baseline_legacy_oos_ranging_trades: int = Field(..., ge=0)
    baseline_legacy_oos_ranging_pnl_usd: float = 0.0

    @field_validator("is_start_utc", "is_end_utc", "oos_start_utc", "oos_end_utc")
    @classmethod
    def _norm_fold_dts(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class MultiFoldSummary(_StrictBaseModel):
    scheme: Literal["anchored_expanding", "rolling_window"]
    total_folds: int = Field(..., ge=0)
    regime_filtered_positive_oos_folds: int = Field(..., ge=0)
    baseline_legacy_positive_oos_folds: int = Field(..., ge=0)
    regime_filtered_mean_oos_return_pct: float = 0.0
    baseline_legacy_mean_oos_return_pct: float = 0.0
    regime_filtered_median_oos_return_pct: float = 0.0
    baseline_legacy_median_oos_return_pct: float = 0.0
    regime_filtered_worst_oos_dd_pct: float = 0.0
    baseline_legacy_worst_oos_dd_pct: float = 0.0
    regime_filtered_total_oos_trades: int = Field(..., ge=0)
    baseline_legacy_total_oos_trades: int = Field(..., ge=0)


class MultiFoldSuite(_StrictBaseModel):
    scheme: Literal["anchored_expanding", "rolling_window"]
    folds: list[WalkForwardFoldResult]
    summary: MultiFoldSummary


class MultiFoldWalkForwardSection(_StrictBaseModel):
    anchored_expanding: MultiFoldSuite
    rolling_window: MultiFoldSuite


class RangingResearchReport(_StrictBaseModel):
    metadata: ResearchMetadata
    dataset_provenance: DatasetProvenance
    primary_walk_forward_60_40: PrimaryWalkForwardSection
    multi_fold_walk_forward: MultiFoldWalkForwardSection
    regime_exposure_and_blocks: RegimeExposureAndBlocks
    trade_regime_breakdown: dict[str, dict[str, dict[str, RegimeTradeBreakdown]]]
    per_symbol_attribution: dict[str, dict[str, dict[str, SymbolPerformanceBreakdown]]]
    trades: dict[str, list[EnrichedTradeRecord]]
    limitations_and_disclosures: list[str]
