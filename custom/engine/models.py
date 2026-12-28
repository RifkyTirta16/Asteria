"""Pydantic v2 domain models for the AI Trading Desk, Risk Gate, and Paper Trader.

Unit conventions (explicitly documented to prevent scaling errors):
- RiskConfig & RiskDecision `*_pct` fields (e.g., `max_risk_per_trade_pct=0.01`,
  `max_daily_drawdown_pct=0.05`, `min_liquidation_buffer_pct=0.25`,
  `actual_risk_pct`, `stop_distance_pct`, `daily_drawdown_pct`) use DECIMAL
  FRACTIONS (0.01 == 1%, 0.05 == 5%), matching RiskConfig's validation bounds.
- AccountState `daily_drawdown_pct` also uses DECIMAL FRACTION (0.05 == 5%) so
  it compares directly against `RiskConfig.max_daily_drawdown_pct`.
- AccountStats display metrics (`win_rate_pct`, `max_drawdown_pct`, `return_pct`,
  `daily_drawdown_pct`) and `ClosedTrade.return_on_margin_pct` use PERCENTAGE
  POINTS (0.0 to 100.0, e.g., 5.0 == 5.0%).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from custom.data.schemas import RegimeLiteral


StrategyProfileLiteral = Literal[
    "regime_filtered",
    "baseline_legacy",
    "range_mean_reversion",
    "structural_trend_v2",
]

CopilotTicketStatus = Literal[
    "PENDING_CONFIRMATION",
    "CONFIRMED_PAPER",
    "REJECTED_BY_RISK_GATE",
    "EXPIRED",
    "CANCELLED",
]


def _ensure_utc(value: datetime) -> datetime:
    """Normalize datetimes to timezone-aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class _StrictBaseModel(BaseModel):
    """Base model forbidding non-finite floats (NaN/Inf) for strict JSON safety."""

    model_config = ConfigDict(allow_inf_nan=False)


class RiskConfig(_StrictBaseModel):
    """Hardcoded risk engine constraints enforced deterministically by RiskGate.

    Hard bounds are enforced at schema validation time so neither environment
    variables nor AI output can bypass capital preservation limits.
    """

    max_risk_per_trade_pct: float = Field(
        default=0.01,
        gt=0.0,
        le=0.02,
        description="Max fraction of account equity risked per trade (0 < x <= 0.02, hard cap 2%).",
    )
    max_leverage: float = Field(
        default=5.0,
        ge=1.0,
        le=10.0,
        description="Maximum permitted isolated leverage per trade (1.0 <= x <= 10.0).",
    )
    min_rr_ratio: float = Field(
        default=2.0,
        ge=2.0,
        description="Minimum required reward-to-risk ratio (hard floor >= 2.0).",
    )
    max_daily_drawdown_pct: float = Field(
        default=0.05,
        gt=0.0,
        le=0.20,
        description="Daily equity drawdown kill-switch threshold as fraction (default 0.05 = 5%).",
    )
    max_open_positions: int = Field(
        default=3,
        ge=1,
        le=20,
        description="Maximum number of simultaneous open paper positions.",
    )
    max_total_exposure_leverage: float = Field(
        default=5.0,
        ge=1.0,
        le=20.0,
        description="Maximum aggregate portfolio notional / equity ratio across all open positions.",
    )
    min_liquidation_buffer_pct: float = Field(
        default=0.25,
        gt=0.0,
        lt=0.95,
        description=(
            "Minimum fractional safety buffer between stop-loss and estimated isolated "
            "liquidation price: stop distance <= (1 - buffer) * liquidation distance."
        ),
    )
    atr_stop_multiplier: float = Field(
        default=1.5,
        gt=0.0,
        le=10.0,
        description="Baseline ATR multiplier used by deterministic setup construction.",
    )
    min_atr_stop_multiplier: float = Field(
        default=0.5,
        gt=0.0,
        le=5.0,
        description="Minimum allowed stop distance in ATR multiples to block noise-stop sizing traps.",
    )
    max_atr_stop_multiplier_warn: float = Field(
        default=4.0,
        gt=0.5,
        le=20.0,
        description="Warn when stop distance exceeds this multiple of ATR.",
    )
    max_abs_hourly_funding_rate: float = Field(
        default=0.0005,
        gt=0.0,
        le=0.05,
        description=(
            "Maximum tolerable adverse hourly funding rate magnitude "
            "(0.0005 = 0.05%/hr ~= 438% APR crowding guard)."
        ),
    )
    maintenance_margin_rate: float = Field(
        default=0.005,
        gt=0.0,
        lt=0.5,
        description="Conservative isolated maintenance margin rate used for liquidation estimation (0.5%).",
    )
    max_same_direction_correlated_positions: int = Field(
        default=2,
        ge=1,
        le=20,
        description="Max open positions allowed in the same direction within one correlated cluster.",
    )
    max_correlated_direction_risk_pct: float = Field(
        default=0.02,
        gt=0.0,
        le=0.05,
        description=(
            "Max combined risk-at-stop fraction of equity across same-direction positions "
            "in a correlated cluster (default 0.02 = 2%)."
        ),
    )
    correlated_clusters: dict[str, list[str]] = Field(
        default_factory=lambda: {"crypto_majors": ["BTC", "ETH", "SOL"]},
        description="Mapping of cluster name -> list of correlated perp symbols.",
    )
    entry_fee_slippage_buffer_pct: float = Field(
        default=0.002,
        ge=0.0,
        le=0.05,
        description=(
            "Conservative fractional buffer on proposed notional (default 0.002 = 0.2%) "
            "included in RiskGate margin+cash capacity checks to cover entry fee & slippage."
        ),
    )
    cooldown_minutes_after_stop: int = Field(
        default=360,
        ge=0,
        le=10_080,
        description=(
            "Post-stop whipsaw cooldown in minutes for same-symbol same-side re-entries "
            "after STOP_LOSS or LIQUIDATION (default 360 = 6 hours; 0 disables)."
        ),
    )
    max_consecutive_losses: int = Field(
        default=0,
        ge=0,
        le=50,
        description=(
            "Optional consecutive-loss circuit breaker threshold (0 disables; > 0 triggers "
            "kill-switch when streak of recent consecutive realized losses reaches limit)."
        ),
    )

    @field_validator("correlated_clusters")
    @classmethod
    def _normalize_clusters(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        normalized: dict[str, list[str]] = {}
        for cluster_name, symbols in value.items():
            key = str(cluster_name).strip()
            if not key:
                continue
            normalized[key] = [str(sym).strip().upper() for sym in symbols if str(sym).strip()]
        return normalized

    @classmethod
    def from_env(cls) -> "RiskConfig":
        """Construct a validated RiskConfig from optional environment overrides."""
        overrides: dict[str, Any] = {}
        env_map: dict[str, tuple[str, type]] = {
            "RISK_MAX_PER_TRADE_PCT": ("max_risk_per_trade_pct", float),
            "RISK_MAX_LEVERAGE": ("max_leverage", float),
            "RISK_MIN_RR": ("min_rr_ratio", float),
            "RISK_MAX_DAILY_DRAWDOWN_PCT": ("max_daily_drawdown_pct", float),
            "RISK_MAX_OPEN_POSITIONS": ("max_open_positions", int),
            "RISK_MAX_TOTAL_EXPOSURE_LEVERAGE": ("max_total_exposure_leverage", float),
            "RISK_MAX_CORRELATED_POSITIONS": ("max_same_direction_correlated_positions", int),
            "RISK_MAX_CORRELATED_RISK_PCT": ("max_correlated_direction_risk_pct", float),
            "RISK_ENTRY_FEE_SLIPPAGE_BUFFER_PCT": ("entry_fee_slippage_buffer_pct", float),
            "RISK_COOLDOWN_MINUTES_AFTER_STOP": ("cooldown_minutes_after_stop", int),
            "RISK_MAX_CONSECUTIVE_LOSSES": ("max_consecutive_losses", int),
        }
        for env_key, (field_name, caster) in env_map.items():
            raw = os.getenv(env_key, "").strip()
            if raw:
                overrides[field_name] = caster(raw)
        return cls(**overrides)


class TradeProposal(_StrictBaseModel):
    """Untrusted trade setup proposed by the AI Trading Desk or operator.

    Validation of stop placement, R:R, leverage, sizing, and liquidation safety
    is intentionally deferred to `RiskGate.evaluate()` so every violation yields
    explicit, auditable rejection reasons rather than raw schema errors.
    """

    symbol: str
    side: Literal["LONG", "SHORT", "PASS"]
    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    requested_leverage: float = 3.0
    atr_value: Optional[float] = None
    atr_timeframe: Optional[str] = None
    thesis: str = ""
    invalidation_condition: str = ""
    source_mode: Literal["llm", "deterministic_fallback"] = "deterministic_fallback"
    timestamp_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("symbol must be a non-empty string")
        return cleaned

    @field_validator("timestamp_utc")
    @classmethod
    def _normalize_timestamp(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class AgentOpinion(_StrictBaseModel):
    """Structured opinion produced by a single desk agent (Analyst or Bear Skeptic)."""

    agent_id: str
    agent_name: str
    role: Literal["analyst", "skeptic"]
    stance: Literal["LONG", "SHORT", "PASS", "PROCEED", "CAUTION", "VETO"]
    thesis: str
    key_drivers: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    invalidation_triggers: list[str] = Field(default_factory=list)
    raw_metrics_used: dict[str, Any] = Field(default_factory=dict)


class DebateResult(_StrictBaseModel):
    """Combined multi-agent debate outcome (Analyst + Bear Skeptic -> TradeProposal)."""

    symbol: str
    generated_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    analysis_mode: Literal["llm", "deterministic_fallback"]
    provider_used: str
    analyst_opinion: AgentOpinion
    skeptic_opinion: AgentOpinion
    vetoed_by_skeptic: bool = False
    proposal: TradeProposal
    notes: list[str] = Field(default_factory=list)

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("generated_at_utc")
    @classmethod
    def _normalize_generated_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class RiskDecision(_StrictBaseModel):
    """Deterministic output of `RiskGate.evaluate()`."""

    approved: bool
    symbol: str
    side: Literal["LONG", "SHORT", "PASS"]
    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    rr_ratio: Optional[float] = None
    stop_distance_usd: Optional[float] = None
    stop_distance_pct: Optional[float] = Field(
        default=None,
        description="Stop distance as a decimal fraction of entry price (e.g. 0.02 = 2%).",
    )
    risk_budget_usd: float = 0.0
    actual_risk_usd: float = 0.0
    actual_risk_pct: float = Field(
        default=0.0,
        description="Actual dollar risk as a decimal fraction of equity (e.g. 0.01 = 1%).",
    )
    position_size_coins: float = 0.0
    notional_usd: float = 0.0
    margin_required_usd: float = 0.0
    requested_leverage: float = 0.0
    effective_leverage: float = Field(
        default=0.0,
        description="Isolated position leverage applied (notional_usd / margin_required_usd).",
    )
    account_leverage: float = Field(
        default=0.0,
        description="Single-position notional exposure relative to total equity (notional_usd / equity_usd).",
    )
    projected_total_exposure_leverage: float = Field(
        default=0.0,
        description="Total portfolio notional (existing + proposed) divided by equity.",
    )
    estimated_liquidation_price: Optional[float] = None
    liquidation_buffer_pct: Optional[float] = Field(
        default=None,
        description="Fractional safety buffer: 1 - (stop_dist / liq_dist). Must be >= min_liquidation_buffer_pct.",
    )
    leverage_clamped: bool = False
    daily_drawdown_pct: float = Field(
        default=0.0,
        description="Current daily equity drawdown as a decimal fraction (e.g. 0.05 = 5%).",
    )
    kill_switch_triggered: bool = False
    rejection_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    evaluated_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("evaluated_at_utc")
    @classmethod
    def _normalize_evaluated_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class PaperPosition(_StrictBaseModel):
    """Open isolated-margin simulated perpetual futures position."""

    position_id: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    size_coins: float = Field(..., gt=0.0)
    entry_price: float = Field(..., gt=0.0)
    entry_fill_price: float = Field(..., gt=0.0)
    mark_price: float = Field(..., gt=0.0)
    stop_loss: float = Field(..., gt=0.0)
    take_profit: float = Field(..., gt=0.0)
    liquidation_price: float = Field(..., gt=0.0)
    leverage: float = Field(..., ge=1.0)
    notional_usd: float = Field(..., gt=0.0)
    margin_locked_usd: float = Field(..., gt=0.0)
    entry_fee_usd: float = Field(..., ge=0.0)
    cumulative_funding_usd: float = Field(
        default=0.0,
        description="Cumulative hourly funding settled while open (negative = paid, positive = received).",
    )
    last_funding_hour_utc: Optional[datetime] = None
    initial_stop_distance_usd: Optional[float] = Field(
        default=None,
        ge=0.0,
        description="Original stop distance from entry_fill_price at open for trailing-stop R multiples.",
    )
    trailing_active: bool = False
    unrealized_pnl_usd: float = 0.0
    thesis: str = ""
    opened_at_utc: datetime
    updated_at_utc: datetime

    @field_validator("opened_at_utc", "updated_at_utc")
    @classmethod
    def _normalize_timestamps(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @field_validator("last_funding_hour_utc")
    @classmethod
    def _normalize_last_funding_hour(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(value) if value is not None else None


class ClosedTrade(_StrictBaseModel):
    """Completed simulated paper trade persisted in the SQLite journal."""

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
    total_funding_usd: float = Field(
        default=0.0,
        description="Net cumulative funding settled over the life of the trade (negative = paid, positive = received).",
    )
    gross_pnl_usd: float
    realized_pnl_usd: float = Field(
        ...,
        description=(
            "Net realized PnL after entry/exit fees AND cumulative funding "
            "(and isolated margin floor if liquidated)."
        ),
    )
    return_on_margin_pct: float = Field(
        ...,
        description="Net realized PnL as percentage points of locked margin (e.g. 25.0 = +25%).",
    )
    bankruptcy_capped: bool = False
    close_reason: Literal["STOP_LOSS", "TAKE_PROFIT", "LIQUIDATION", "MANUAL"]
    thesis: str = ""
    opened_at_utc: datetime
    closed_at_utc: datetime

    @field_validator("opened_at_utc", "closed_at_utc")
    @classmethod
    def _normalize_timestamps(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class AccountState(_StrictBaseModel):
    """Current live state of the simulated paper-trading account."""

    paper_trading_only: Literal[True] = True
    initial_balance_usd: float
    cash_balance_usd: float
    margin_locked_usd: float
    unrealized_pnl_usd: float
    equity_usd: float
    daily_start_equity_usd: float
    daily_date_utc: str
    daily_drawdown_pct: float = Field(
        ...,
        description="Current daily equity drawdown as decimal fraction (0.05 = 5%, matches RiskConfig).",
    )
    peak_equity_usd: float
    open_positions: list[PaperPosition] = Field(default_factory=list)
    updated_at_utc: datetime

    @field_validator("updated_at_utc")
    @classmethod
    def _normalize_updated_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class AccountStats(_StrictBaseModel):
    """Honest, fee-inclusive performance statistics for the paper trading journal."""

    paper_trading_only: Literal[True] = True
    initial_balance_usd: float
    current_equity_usd: float
    cash_balance_usd: float
    margin_locked_usd: float
    unrealized_pnl_usd: float
    net_realized_pnl_usd: float
    gross_profit_usd: float
    gross_loss_usd: float
    total_fees_usd: float
    total_funding_usd: float = Field(
        default=0.0,
        description="Cumulative funding across all closed and open positions (negative = paid, positive = received).",
    )
    return_pct: float = Field(..., description="Total account return in percentage points (e.g. 12.5 = +12.5%).")
    daily_start_equity_usd: float
    daily_drawdown_pct: float = Field(..., description="Current daily drawdown in percentage points (e.g. 2.5 = 2.5%).")
    max_drawdown_pct: float = Field(..., description="Max peak-to-trough equity drawdown in percentage points (0-100).")
    total_trades: int
    wins: int
    losses: int
    breakeven: int
    open_positions_count: int
    win_rate_pct: float = Field(..., description="Percentage of closed trades with net PnL > 0 (0-100).")
    profit_factor: Optional[float] = Field(
        default=None,
        description=(
            "gross_profit_usd / gross_loss_usd when gross_loss_usd > 0; "
            "None when there are no losing trades (avoids non-standard JSON Infinity/NaN)."
        ),
    )
    profit_factor_note: str = Field(
        default="no_closed_trades",
        description="Explicit status: 'computed', 'no_closed_trades', or 'no_losses_yet_unbounded'.",
    )


class FundingPayment(_StrictBaseModel):
    """Single hourly perpetual funding settlement applied to an open paper position."""

    position_id: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    funding_hour_utc: datetime
    funding_rate_hourly: float
    notional_usd: float = Field(..., ge=0.0)
    payment_usd: float = Field(
        ...,
        description="Signed cash impact of funding settlement (negative = paid, positive = received).",
    )

    @field_validator("funding_hour_utc")
    @classmethod
    def _normalize_funding_hour(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class BacktestSplitMetrics(_StrictBaseModel):
    """Performance metrics for a walk-forward backtest window (overall / in-sample / out-of-sample)."""

    window_name: Literal["overall", "in_sample", "out_of_sample"]
    start_utc: datetime
    end_utc: datetime
    bars_evaluated: int = Field(..., ge=0)
    total_trades: int = Field(..., ge=0)
    wins: int = Field(..., ge=0)
    losses: int = Field(..., ge=0)
    win_rate_pct: float = 0.0
    profit_factor: Optional[float] = None
    profit_factor_note: str = "no_closed_trades"
    expectancy_usd: float = 0.0
    net_return_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    total_fees_usd: float = 0.0
    total_funding_usd: float = 0.0
    buy_and_hold_return_pct: float = 0.0
    excess_return_vs_bh_pct: float = 0.0
    sharpe_ratio: Optional[float] = Field(
        default=None,
        description=(
            "Annualized Sharpe ratio (sqrt(8760), rf=0) from hourly bar equity returns; "
            "None if < 2 returns or zero std."
        ),
    )
    sortino_ratio: Optional[float] = Field(
        default=None,
        description=(
            "Annualized Sortino ratio (sqrt(8760), MAR=0) from hourly bar equity returns; "
            "None if < 2 returns or zero downside deviation."
        ),
    )
    warnings: list[str] = Field(default_factory=list)

    @field_validator("start_utc", "end_utc")
    @classmethod
    def _normalize_window_times(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class BacktestReport(_StrictBaseModel):
    """Walk-forward out-of-sample backtest report comparing strategy vs buy-and-hold."""

    symbols: list[str]
    days: int = Field(..., ge=0)
    train_ratio: float = Field(..., gt=0.0, lt=1.0)
    strategy_profile: StrategyProfileLiteral = "regime_filtered"
    trailing_stop_enabled: bool = True
    initial_balance_usd: float = Field(..., gt=0.0)
    final_equity_usd: float
    overall: BacktestSplitMetrics
    in_sample: BacktestSplitMetrics
    out_of_sample: BacktestSplitMetrics
    per_symbol_buy_and_hold_pct: dict[str, float] = Field(default_factory=dict)
    trades_sample: list[ClosedTrade] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class BacktestBarDecisionRecord(_StrictBaseModel):
    """Per-bar, per-symbol telemetry captured by `WalkForwardBacktester.run_detailed`."""

    bar_ts_ms: int = Field(..., ge=0)
    bar_close_utc: datetime
    in_sample: bool
    symbol: str
    regime_1h: RegimeLiteral = "unknown"
    adx_1h: Optional[float] = None
    er_1h: Optional[float] = None
    trend_bias_1h: Literal["bullish", "bearish", "neutral"] = "neutral"
    atr_pct_1h: Optional[float] = None
    regime_4h: RegimeLiteral = "unknown"
    adx_4h: Optional[float] = None
    trend_bias_4h: Literal["bullish", "bearish", "neutral"] = "neutral"
    skipped_open_position: bool = False
    regime_filter_blocked: bool = False
    analyst_stance: Optional[Literal["LONG", "SHORT", "PASS"]] = None
    analyst_block_reason: Optional[str] = None
    composite_score: Optional[float] = None
    skeptic_stance: Optional[Literal["PROCEED", "CAUTION", "VETO"]] = None
    skeptic_vetoed: bool = False
    skeptic_veto_reasons: list[str] = Field(default_factory=list)
    proposal_side: Optional[Literal["LONG", "SHORT", "PASS"]] = None
    risk_gate_approved: Optional[bool] = None
    risk_gate_rejection_reasons: list[str] = Field(default_factory=list)
    risk_gate_rejection_categories: list[str] = Field(default_factory=list)
    cash_buffer_blocked: bool = False
    entry_veto_reason: Optional[str] = Field(default=None, exclude_if=lambda v: v is None)
    opened_position_id: Optional[str] = None

    @field_validator("bar_close_utc")
    @classmethod
    def _normalize_bar_close_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class BacktestTradeEntryMeta(_StrictBaseModel):
    """Entry-bar regime and indicator context recorded when a paper position opens."""

    position_id: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    entry_bar_ts_ms: int = Field(..., ge=0)
    entry_bar_close_utc: datetime
    entry_in_sample: bool
    entry_regime_1h: RegimeLiteral = "unknown"
    entry_adx_1h: Optional[float] = None
    entry_er_1h: Optional[float] = None
    entry_trend_bias_1h: Literal["bullish", "bearish", "neutral"] = "neutral"
    entry_atr_pct_1h: Optional[float] = None
    entry_regime_4h: RegimeLiteral = "unknown"
    entry_adx_4h: Optional[float] = None
    entry_trend_bias_4h: Literal["bullish", "bearish", "neutral"] = "neutral"
    entry_score: Optional[float] = None

    @field_validator("entry_bar_close_utc")
    @classmethod
    def _normalize_entry_bar_close_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class BacktestTelemetry(_StrictBaseModel):
    """Complete untruncated execution telemetry produced by `run_detailed`."""

    eval_timestamps: list[int]
    split_idx: int = Field(..., ge=1)
    split_ts_ms: int = Field(..., ge=0)
    split_utc: datetime
    bar_close_dts: list[datetime]
    bar_equities: list[float]
    initial_balance_usd: float = Field(..., gt=0.0)
    final_equity_usd: float
    all_trades: list[ClosedTrade] = Field(default_factory=list)
    bar_records: list[BacktestBarDecisionRecord] = Field(default_factory=list)
    entry_meta_by_position_id: dict[str, BacktestTradeEntryMeta] = Field(default_factory=dict)

    @field_validator("split_utc")
    @classmethod
    def _normalize_split_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @field_validator("bar_close_dts")
    @classmethod
    def _normalize_bar_close_dts(cls, values: list[datetime]) -> list[datetime]:
        return [_ensure_utc(v) for v in values]


class CopilotTicket(_StrictBaseModel):
    """Human-in-the-loop 1-click copilot trade ticket (strictly paper-only)."""

    ticket_id: str
    symbol: str
    side: Literal["LONG", "SHORT", "PASS"]
    status: CopilotTicketStatus
    strategy_profile: StrategyProfileLiteral
    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    size_coins: float = 0.0
    notional_usd: float = 0.0
    margin_required_usd: float = 0.0
    effective_leverage: float = 0.0
    risk_usd: float = 0.0
    rr_ratio: Optional[float] = None
    confirm_token: str
    max_entry_drift_bps: float = 30.0
    fincept_prepare_cli_preview: Optional[str] = None
    thesis: str = ""
    rejection_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    paper_position_id: Optional[str] = None
    created_at_utc: datetime
    expires_at_utc: datetime
    resolved_at_utc: Optional[datetime] = None

    @field_validator("created_at_utc", "expires_at_utc")
    @classmethod
    def _normalize_ticket_times(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @field_validator("resolved_at_utc")
    @classmethod
    def _normalize_resolved_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(value) if value is not None else None


class GateCheck(_StrictBaseModel):
    """Single quantitative criterion evaluated by the Fase 4 Graduation Gate."""

    name: str
    passed: bool
    actual: str
    threshold: str
    detail: str


class GraduationGateReport(_StrictBaseModel):
    """Objective pass/fail readiness report before advancing past Paper Copilot."""

    evaluated_at_utc: datetime
    strategy_profile: StrategyProfileLiteral
    days_evaluated: int = Field(..., ge=0)
    ready_for_copilot_paper: bool
    ready_for_controlled_auto: bool
    live_execution_unlocked: bool = False
    checks: list[GateCheck] = Field(default_factory=list)
    verdict_summary: str

    @field_validator("evaluated_at_utc")
    @classmethod
    def _normalize_evaluated_at(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


__all__ = [
    "AccountState",
    "AccountStats",
    "AgentOpinion",
    "BacktestBarDecisionRecord",
    "BacktestReport",
    "BacktestSplitMetrics",
    "BacktestTelemetry",
    "BacktestTradeEntryMeta",
    "ClosedTrade",
    "CopilotTicket",
    "CopilotTicketStatus",
    "DebateResult",
    "FundingPayment",
    "GateCheck",
    "GraduationGateReport",
    "PaperPosition",
    "RiskConfig",
    "RiskDecision",
    "StrategyProfileLiteral",
    "TradeProposal",
]
