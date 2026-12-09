"""180+ Day 1h+4h Walk-Forward & `ranging` Regime Research Runner (R1).

Evaluates the existing deterministic `regime_filtered` (`trailing_stop=True`),
`baseline_legacy` (`trailing_stop=False`), and equal-weighted / per-symbol Buy & Hold
without modifying strategy decision logic, RiskGate rules, or tuning parameters on OOS.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from pydantic import Field, field_validator

from custom.data.collector import DEFAULT_SYMBOLS
from custom.data.historical import fetch_backtest_dataset
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS, TimeframeLiteral
from custom.data.schemas import Candle, FundingHistoryPoint, RegimeLiteral
from custom.engine.backtester import (
    WalkForwardBacktester,
    _compute_buy_and_hold_pct,
)
from custom.engine.models import (
    BacktestBarDecisionRecord,
    BacktestReport,
    BacktestSplitMetrics,
    BacktestTelemetry,
    ClosedTrade,
    RiskConfig,
    StrategyProfileLiteral,
    _StrictBaseModel,
    _ensure_utc,
)
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED

_HOUR_MS = 3_600_000
_WARMUP_1H_BARS = 55
_WARMUP_4H_BARS = 60

DEFAULT_RESEARCH_TIMEFRAMES: tuple[TimeframeLiteral, ...] = ("1h", "4h")
DEFAULT_OUT_JSON = Path("custom/reports/walk_forward_ranging_180d.json")
DEFAULT_OUT_MD = Path("custom/reports/walk_forward_ranging_180d_report.md")

_REGIME_KEYS: tuple[RegimeLiteral, ...] = ("ranging", "trending", "volatile_chop", "unknown")
_TRADE_BUCKETS: tuple[str, ...] = ("ranging", "trending", "volatile_chop", "unknown", "non_ranging")


def _ms_to_utc(timestamp_ms: int) -> datetime:
    return datetime.fromtimestamp(timestamp_ms / 1000.0, tz=timezone.utc)


def _safe_float(value: float, default: float = 0.0) -> float:
    return float(value) if math.isfinite(value) else default


def _safe_optional_float(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return float(value) if math.isfinite(value) else None


# ---------------------------------------------------------------------------
# Strict Pydantic v2 Report Schemas (ConfigDict(allow_inf_nan=False))
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Provenance, Slicing & Multi-Fold Window Builders (Zero Lookahead)
# ---------------------------------------------------------------------------


def _count_1h_gaps(sorted_1h: Sequence[Candle]) -> tuple[int, int]:
    gap_events = 0
    missing_hours = 0
    for i in range(1, len(sorted_1h)):
        delta = sorted_1h[i].timestamp_ms - sorted_1h[i - 1].timestamp_ms
        if delta > _HOUR_MS:
            gap_events += 1
            missing_hours += max(0, (delta // _HOUR_MS) - 1)
    return gap_events, missing_hours


def build_dataset_provenance(
    dataset: dict[str, dict[str, Any]],
    *,
    symbols: Sequence[str],
    requested_days: int,
    timeframes: Sequence[TimeframeLiteral],
    end_time_utc_aligned: datetime,
    warmup_1h_bars: int = _WARMUP_1H_BARS,
    warmup_4h_bars: int = _WARMUP_4H_BARS,
) -> tuple[DatasetProvenance, list[int]]:
    per_symbol: dict[str, SymbolDataCoverage] = {}
    eligible_sets: list[set[int]] = []

    for sym in symbols:
        entry = dataset[sym]
        candles = entry.get("candles") or {}
        c_1h = sorted(list(candles.get("1h") or []), key=lambda c: c.timestamp_ms)
        c_4h = sorted(list(candles.get("4h") or []), key=lambda c: c.timestamp_ms)
        funding = sorted(list(entry.get("funding") or []), key=lambda f: f.timestamp_ms)

        gap_events, missing_hours = _count_1h_gaps(c_1h)
        eligible = {c.timestamp_ms for c in c_1h[warmup_1h_bars:]}
        eligible_sets.append(eligible)

        first_1h_ms = c_1h[0].timestamp_ms if c_1h else None
        warmup_4h_count = (
            sum(1 for c in c_4h if c.timestamp_ms < first_1h_ms)
            if first_1h_ms is not None
            else 0
        )

        per_symbol[sym] = SymbolDataCoverage(
            symbol=sym,
            candles_1h_count=len(c_1h),
            candles_1h_first_utc=_ms_to_utc(c_1h[0].timestamp_ms) if c_1h else None,
            candles_1h_last_utc=_ms_to_utc(c_1h[-1].timestamp_ms) if c_1h else None,
            candles_1h_missing_hour_gaps=gap_events,
            candles_1h_missing_hours_total=missing_hours,
            candles_4h_count=len(c_4h),
            candles_4h_first_utc=_ms_to_utc(c_4h[0].timestamp_ms) if c_4h else None,
            candles_4h_last_utc=_ms_to_utc(c_4h[-1].timestamp_ms) if c_4h else None,
            candles_4h_warmup_count=warmup_4h_count,
            funding_count=len(funding),
            funding_first_utc=_ms_to_utc(funding[0].timestamp_ms) if funding else None,
            funding_last_utc=_ms_to_utc(funding[-1].timestamp_ms) if funding else None,
        )

    union_ts = sorted(set().union(*eligible_sets)) if eligible_sets else []
    common_ts = sorted(set.intersection(*eligible_sets)) if eligible_sets else []
    if not union_ts:
        raise ValueError("No eligible evaluation timestamps found after 1h warmup.")

    eval_start_ts = union_ts[0]
    eval_end_ts = union_ts[-1]
    span_hours = max(0, (eval_end_ts - eval_start_ts + _HOUR_MS) // _HOUR_MS)
    eval_days_span = span_hours / 24.0

    provenance = DatasetProvenance(
        requested_days=requested_days,
        timeframes=list(timeframes),
        end_time_utc_aligned=end_time_utc_aligned,
        warmup_1h_bars=warmup_1h_bars,
        warmup_4h_bars=warmup_4h_bars,
        api_5000_bar_cap_disclosed={
            "15m": "~5,000 bars max (~52.08 days); excluded from R1 180+d benchmark to avoid OOS-only contamination",
            "1h": "~5,000 bars max (~208.33 days rolling retention); --days 205 stays safely inside ceiling",
            "4h": "~5,000 bars max (~833.33 days); covers 205d + 10d warmup cleanly",
        },
        zero_fabricated_candles=True,
        eval_start_utc=_ms_to_utc(eval_start_ts),
        eval_end_utc=_ms_to_utc(eval_end_ts + _HOUR_MS),
        eval_bars_union=len(union_ts),
        eval_bars_common_aligned=len(common_ts),
        eval_days_span=round(eval_days_span, 2),
        meets_180d_requirement=(len(union_ts) >= 4320 and eval_days_span >= 180.0),
        per_symbol=per_symbol,
    )
    return provenance, union_ts


def slice_dataset_for_window(
    dataset: dict[str, dict[str, Any]],
    *,
    symbols: Sequence[str],
    start_ts: int,
    end_ts: int,
    warmup_1h_bars: int = _WARMUP_1H_BARS,
) -> dict[str, dict[str, Any]]:
    """Return a strictly zero-lookahead copy of `dataset` restricted to `[start_ts, end_ts]`.

    - `1h` includes up to `warmup_1h_bars` immediately preceding `start_ts` plus `[start_ts, end_ts]`.
    - `4h` includes only candles whose close (`timestamp_ms + 4h`) <= `end_ts + 1h`.
    - `funding` includes only points with `timestamp_ms <= end_ts`.
    - `15m` is omitted (`1h+4h` research).
    """
    sliced: dict[str, dict[str, Any]] = {}
    end_close_ms = end_ts + _HOUR_MS
    four_h_ms = TIMEFRAME_INTERVAL_MS["4h"]

    for sym in symbols:
        entry = dataset[sym]
        candles = entry.get("candles") or {}
        full_1h: list[Candle] = sorted(list(candles.get("1h") or []), key=lambda c: c.timestamp_ms)
        full_4h: list[Candle] = sorted(list(candles.get("4h") or []), key=lambda c: c.timestamp_ms)
        full_funding: list[FundingHistoryPoint] = sorted(
            list(entry.get("funding") or []), key=lambda f: f.timestamp_ms
        )

        pre_1h = [c for c in full_1h if c.timestamp_ms < start_ts][-warmup_1h_bars:]
        in_win_1h = [c for c in full_1h if start_ts <= c.timestamp_ms <= end_ts]
        win_4h = [c for c in full_4h if c.timestamp_ms + four_h_ms <= end_close_ms]
        win_funding = [f for f in full_funding if f.timestamp_ms <= end_ts]

        sliced[sym] = {
            "candles": {
                "1h": [*pre_1h, *in_win_1h],
                "4h": win_4h,
            },
            "funding": win_funding,
        }
    return sliced


def build_multi_fold_windows(
    eval_timestamps: Sequence[int],
    *,
    n_folds: int = 4,
    oos_fold_bars: int = 720,
) -> dict[Literal["anchored_expanding", "rolling_window"], list[tuple[int, int, int]]]:
    """Build `(window_start_idx, is_bars, oos_bars)` tuples for anchored & rolling WF suites."""
    m = len(eval_timestamps)
    if m < 20:
        raise ValueError(f"Need >= 20 eval bars for multi-fold walk-forward, got {m}.")

    if m >= n_folds * oos_fold_bars + 240:
        oos_bars = oos_fold_bars
        actual_folds = n_folds
    else:
        oos_bars = max(4, m // (n_folds + 2))
        actual_folds = n_folds
        while actual_folds > 1 and (m - actual_folds * oos_bars) < max(4, oos_bars):
            actual_folds -= 1

    anchor_is_bars = m - actual_folds * oos_bars
    if anchor_is_bars < 4:
        raise ValueError(f"Insufficient anchor IS bars ({anchor_is_bars}) for {m} eval bars.")

    anchored: list[tuple[int, int, int]] = []
    rolling: list[tuple[int, int, int]] = []
    for k in range(actual_folds):
        oos_start_idx = anchor_is_bars + k * oos_bars
        anchored.append((0, oos_start_idx, oos_bars))
        rolling_start_idx = k * oos_bars
        rolling.append((rolling_start_idx, anchor_is_bars, oos_bars))

    return {
        "anchored_expanding": anchored,
        "rolling_window": rolling,
    }


# ---------------------------------------------------------------------------
# Telemetry Aggregation Helpers
# ---------------------------------------------------------------------------


def _summarize_bar_regimes(records: Sequence[BacktestBarDecisionRecord]) -> BarRegimeSummary:
    counts: dict[str, int] = {k: 0 for k in _REGIME_KEYS}
    for rec in records:
        counts[rec.regime_1h] = counts.get(rec.regime_1h, 0) + 1
    total = len(records)
    pcts: dict[str, float] = {
        k: round((counts[k] / total) * 100.0, 2) if total > 0 else 0.0
        for k in _REGIME_KEYS
    }
    return BarRegimeSummary(
        bars_evaluated=total,
        bar_regime_counts=counts,
        bar_regime_pct=pcts,
    )


def _summarize_profile_signals(records: Sequence[BacktestBarDecisionRecord]) -> ProfileSignalStats:
    analyst_reasons: dict[str, int] = {}
    skeptic_reasons: dict[str, int] = {}
    risk_cats: dict[str, int] = {}
    in_rng_analyst: dict[str, int] = {}
    in_rng_skeptic: dict[str, int] = {}

    skipped_open = 0
    analyst_eval = 0
    sig_long = 0
    sig_short = 0
    sig_pass = 0
    reg_blocked = 0
    sk_veto = 0
    rg_rej = 0
    cash_blk = 0
    approved = 0

    rng_bars = 0
    rng_skipped = 0
    rng_long = 0
    rng_short = 0
    rng_pass = 0
    rng_reg_blk = 0
    rng_sk_veto = 0
    rng_rg_rej = 0
    rng_approved = 0

    for r in records:
        is_rng = r.regime_1h == "ranging"
        if is_rng:
            rng_bars += 1

        if r.skipped_open_position:
            skipped_open += 1
            if is_rng:
                rng_skipped += 1
            continue

        analyst_eval += 1
        if r.analyst_stance == "LONG":
            sig_long += 1
            if is_rng:
                rng_long += 1
        elif r.analyst_stance == "SHORT":
            sig_short += 1
            if is_rng:
                rng_short += 1
        elif r.analyst_stance == "PASS":
            sig_pass += 1
            if is_rng:
                rng_pass += 1

        if r.regime_filter_blocked:
            reg_blocked += 1
            if is_rng:
                rng_reg_blk += 1

        if r.analyst_block_reason:
            analyst_reasons[r.analyst_block_reason] = (
                analyst_reasons.get(r.analyst_block_reason, 0) + 1
            )
            if is_rng:
                in_rng_analyst[r.analyst_block_reason] = (
                    in_rng_analyst.get(r.analyst_block_reason, 0) + 1
                )

        if r.skeptic_vetoed:
            sk_veto += 1
            if is_rng:
                rng_sk_veto += 1
            for vr in r.skeptic_veto_reasons:
                skeptic_reasons[vr] = skeptic_reasons.get(vr, 0) + 1
                if is_rng:
                    in_rng_skeptic[vr] = in_rng_skeptic.get(vr, 0) + 1

        if r.risk_gate_approved is False:
            rg_rej += 1
            if is_rng:
                rng_rg_rej += 1
            for rc in r.risk_gate_rejection_categories:
                risk_cats[rc] = risk_cats.get(rc, 0) + 1

        if r.cash_buffer_blocked:
            cash_blk += 1

        if r.opened_position_id is not None:
            approved += 1
            if is_rng:
                rng_approved += 1

    return ProfileSignalStats(
        bars_evaluated=len(records),
        skipped_open_position=skipped_open,
        analyst_evaluated_bars=analyst_eval,
        signals_long=sig_long,
        signals_short=sig_short,
        signals_pass=sig_pass,
        regime_filter_blocked_count=reg_blocked,
        skeptic_vetoes=sk_veto,
        risk_gate_rejections=rg_rej,
        cash_buffer_blocked=cash_blk,
        approved_entries=approved,
        analyst_block_reasons=dict(sorted(analyst_reasons.items())),
        skeptic_veto_reasons=dict(sorted(skeptic_reasons.items())),
        risk_gate_rejection_categories=dict(sorted(risk_cats.items())),
        in_ranging_bars_evaluated=rng_bars,
        in_ranging_skipped_open_position=rng_skipped,
        in_ranging_signals_long=rng_long,
        in_ranging_signals_short=rng_short,
        in_ranging_signals_pass=rng_pass,
        in_ranging_regime_filter_blocked=rng_reg_blk,
        in_ranging_skeptic_vetoes=rng_sk_veto,
        in_ranging_risk_gate_rejections=rng_rg_rej,
        in_ranging_approved_entries=rng_approved,
        in_ranging_analyst_block_reasons=dict(sorted(in_rng_analyst.items())),
        in_ranging_skeptic_veto_reasons=dict(sorted(in_rng_skeptic.items())),
    )


def _enrich_trades(telemetry: BacktestTelemetry) -> list[EnrichedTradeRecord]:
    exit_regime_lookup: dict[tuple[datetime, str], RegimeLiteral] = {
        (rec.bar_close_utc, rec.symbol): rec.regime_1h for rec in telemetry.bar_records
    }
    enriched: list[EnrichedTradeRecord] = []
    for trade in telemetry.all_trades:
        meta = telemetry.entry_meta_by_position_id[trade.position_id]
        exit_window: Literal["in_sample", "out_of_sample"] = (
            "in_sample" if trade.closed_at_utc <= telemetry.split_utc else "out_of_sample"
        )
        holding_hours = max(
            0.0, (trade.closed_at_utc - trade.opened_at_utc).total_seconds() / 3600.0
        )
        exit_regime = exit_regime_lookup.get((trade.closed_at_utc, trade.symbol), "unknown")
        enriched.append(
            EnrichedTradeRecord(
                trade_id=trade.trade_id,
                position_id=trade.position_id,
                symbol=trade.symbol,
                side=trade.side,
                size_coins=trade.size_coins,
                entry_price=trade.entry_price,
                entry_fill_price=trade.entry_fill_price,
                exit_price=trade.exit_price,
                exit_fill_price=trade.exit_fill_price,
                stop_loss=trade.stop_loss,
                take_profit=trade.take_profit,
                liquidation_price=trade.liquidation_price,
                leverage=trade.leverage,
                entry_notional_usd=trade.entry_notional_usd,
                exit_notional_usd=trade.exit_notional_usd,
                margin_locked_usd=trade.margin_locked_usd,
                entry_fee_usd=trade.entry_fee_usd,
                exit_fee_usd=trade.exit_fee_usd,
                total_fee_usd=trade.total_fee_usd,
                total_funding_usd=trade.total_funding_usd,
                gross_pnl_usd=trade.gross_pnl_usd,
                realized_pnl_usd=trade.realized_pnl_usd,
                return_on_margin_pct=trade.return_on_margin_pct,
                bankruptcy_capped=trade.bankruptcy_capped,
                close_reason=trade.close_reason,
                thesis=trade.thesis,
                opened_at_utc=trade.opened_at_utc,
                closed_at_utc=trade.closed_at_utc,
                entry_bar_ts_ms=meta.entry_bar_ts_ms,
                entry_regime_1h=meta.entry_regime_1h,
                entry_adx_1h=meta.entry_adx_1h,
                entry_er_1h=meta.entry_er_1h,
                entry_trend_bias_1h=meta.entry_trend_bias_1h,
                entry_atr_pct_1h=meta.entry_atr_pct_1h,
                entry_regime_4h=meta.entry_regime_4h,
                entry_adx_4h=meta.entry_adx_4h,
                entry_trend_bias_4h=meta.entry_trend_bias_4h,
                entry_score=meta.entry_score,
                exit_regime_1h=exit_regime,
                holding_hours=round(holding_hours, 2),
                entry_in_sample=meta.entry_in_sample,
                exit_window=exit_window,
                crossed_split_boundary=(meta.entry_in_sample and exit_window == "out_of_sample"),
            )
        )
    return enriched


def _compute_regime_trade_breakdown(
    bucket: Literal["ranging", "trending", "volatile_chop", "unknown", "non_ranging"],
    trades: Sequence[EnrichedTradeRecord],
    *,
    initial_balance_usd: float,
    total_window_gross_loss_usd: float,
) -> RegimeTradeBreakdown:
    total = len(trades)
    wins = sum(1 for t in trades if t.realized_pnl_usd > 0.0)
    losses = sum(1 for t in trades if t.realized_pnl_usd < 0.0)
    breakeven = total - wins - losses
    win_rate = (wins / total * 100.0) if total > 0 else 0.0

    gross_profit = sum(t.realized_pnl_usd for t in trades if t.realized_pnl_usd > 0.0)
    gross_loss = abs(sum(t.realized_pnl_usd for t in trades if t.realized_pnl_usd < 0.0))
    gross_pnl = sum(t.gross_pnl_usd for t in trades)
    net_pnl = sum(t.realized_pnl_usd for t in trades)
    total_fees = sum(t.total_fee_usd for t in trades)
    total_funding = sum(t.total_funding_usd for t in trades)
    avg_rom = (sum(t.return_on_margin_pct for t in trades) / total) if total > 0 else 0.0
    avg_hold = (sum(t.holding_hours for t in trades) / total) if total > 0 else 0.0
    expectancy = (net_pnl / total) if total > 0 else 0.0

    if total == 0:
        pf: Optional[float] = None
        pf_note = "no_closed_trades"
    elif gross_loss == 0.0:
        pf = None
        pf_note = "no_losses_yet_unbounded" if gross_profit > 0.0 else "no_profit_or_loss"
    else:
        cand_pf = gross_profit / gross_loss
        pf = cand_pf if math.isfinite(cand_pf) else None
        pf_note = "computed" if pf is not None else "non_finite"

    close_reasons: dict[str, int] = {
        "STOP_LOSS": 0,
        "TAKE_PROFIT": 0,
        "LIQUIDATION": 0,
        "MANUAL": 0,
    }
    for t in trades:
        close_reasons[t.close_reason] = close_reasons.get(t.close_reason, 0) + 1

    # Standalone realized-trade equity curve DD contribution
    eq = initial_balance_usd
    peak = initial_balance_usd
    max_dd_usd = 0.0
    max_dd_pct = 0.0
    for t in sorted(trades, key=lambda item: (item.closed_at_utc, item.opened_at_utc)):
        eq += t.realized_pnl_usd
        if eq > peak:
            peak = eq
        if peak > 0.0:
            dd_usd = peak - eq
            dd_pct = (dd_usd / peak) * 100.0
            if dd_usd > max_dd_usd:
                max_dd_usd = dd_usd
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct

    gross_loss_share = (
        round((gross_loss / total_window_gross_loss_usd) * 100.0, 2)
        if total_window_gross_loss_usd > 0.0
        else None
    )

    return RegimeTradeBreakdown(
        bucket=bucket,
        total_trades=total,
        wins=wins,
        losses=losses,
        breakeven=breakeven,
        win_rate_pct=_safe_float(win_rate),
        profit_factor=_safe_optional_float(pf),
        profit_factor_note=pf_note,
        expectancy_usd=_safe_float(expectancy),
        gross_pnl_usd=_safe_float(gross_pnl),
        net_pnl_usd=_safe_float(net_pnl),
        total_fees_usd=_safe_float(total_fees),
        total_funding_usd=_safe_float(total_funding),
        avg_return_on_margin_pct=_safe_float(avg_rom),
        avg_holding_hours=_safe_float(avg_hold),
        close_reasons=close_reasons,
        realized_curve_max_dd_usd=_safe_float(max_dd_usd),
        realized_curve_max_dd_pct=_safe_float(max_dd_pct),
        gross_loss_share_pct=gross_loss_share,
    )


def _filter_trades_for_window(
    trades: Sequence[EnrichedTradeRecord],
    window: Literal["overall", "in_sample", "out_of_sample"],
) -> list[EnrichedTradeRecord]:
    if window == "overall":
        return list(trades)
    return [t for t in trades if t.exit_window == window]


def _build_trade_regime_map(
    trades: Sequence[EnrichedTradeRecord],
    *,
    initial_balance_usd: float,
) -> dict[str, dict[str, RegimeTradeBreakdown]]:
    out: dict[str, dict[str, RegimeTradeBreakdown]] = {}
    for window in ("overall", "in_sample", "out_of_sample"):
        win_trades = _filter_trades_for_window(trades, window)  # type: ignore[arg-type]
        win_gross_loss = abs(
            sum(t.realized_pnl_usd for t in win_trades if t.realized_pnl_usd < 0.0)
        )
        buckets: dict[str, RegimeTradeBreakdown] = {}
        for bucket in _TRADE_BUCKETS:
            if bucket == "non_ranging":
                b_trades = [t for t in win_trades if t.entry_regime_1h != "ranging"]
            else:
                b_trades = [t for t in win_trades if t.entry_regime_1h == bucket]
            buckets[bucket] = _compute_regime_trade_breakdown(
                bucket,  # type: ignore[arg-type]
                b_trades,
                initial_balance_usd=initial_balance_usd,
                total_window_gross_loss_usd=win_gross_loss,
            )
        out[window] = buckets
    return out


def _build_per_symbol_attribution(
    trades: Sequence[EnrichedTradeRecord],
    *,
    symbols: Sequence[str],
    initial_balance_usd: float,
    bh: BuyAndHoldBenchmark,
) -> dict[str, dict[str, SymbolPerformanceBreakdown]]:
    bh_by_win = {
        "overall": bh.per_symbol_overall_pct,
        "in_sample": bh.per_symbol_in_sample_pct,
        "out_of_sample": bh.per_symbol_out_of_sample_pct,
    }
    out: dict[str, dict[str, SymbolPerformanceBreakdown]] = {}
    for window in ("overall", "in_sample", "out_of_sample"):
        win_trades = _filter_trades_for_window(trades, window)  # type: ignore[arg-type]
        sym_map: dict[str, SymbolPerformanceBreakdown] = {}
        for sym in symbols:
            s_trades = [t for t in win_trades if t.symbol == sym]
            sym_gross_loss = abs(
                sum(t.realized_pnl_usd for t in s_trades if t.realized_pnl_usd < 0.0)
            )
            by_regime: dict[str, RegimeTradeBreakdown] = {}
            for bucket in _TRADE_BUCKETS:
                if bucket == "non_ranging":
                    b_trades = [t for t in s_trades if t.entry_regime_1h != "ranging"]
                else:
                    b_trades = [t for t in s_trades if t.entry_regime_1h == bucket]
                by_regime[bucket] = _compute_regime_trade_breakdown(
                    bucket,  # type: ignore[arg-type]
                    b_trades,
                    initial_balance_usd=initial_balance_usd,
                    total_window_gross_loss_usd=sym_gross_loss,
                )

            total = len(s_trades)
            wins = sum(1 for t in s_trades if t.realized_pnl_usd > 0.0)
            losses = sum(1 for t in s_trades if t.realized_pnl_usd < 0.0)
            wr = (wins / total * 100.0) if total > 0 else 0.0
            gp = sum(t.realized_pnl_usd for t in s_trades if t.realized_pnl_usd > 0.0)
            gl = abs(sum(t.realized_pnl_usd for t in s_trades if t.realized_pnl_usd < 0.0))
            gross_pnl = sum(t.gross_pnl_usd for t in s_trades)
            net_pnl = sum(t.realized_pnl_usd for t in s_trades)
            fees = sum(t.total_fee_usd for t in s_trades)
            funding = sum(t.total_funding_usd for t in s_trades)
            exp = (net_pnl / total) if total > 0 else 0.0

            if total == 0:
                pf: Optional[float] = None
                pf_note = "no_closed_trades"
            elif gl == 0.0:
                pf = None
                pf_note = "no_losses_yet_unbounded" if gp > 0.0 else "no_profit_or_loss"
            else:
                cand_pf = gp / gl
                pf = cand_pf if math.isfinite(cand_pf) else None
                pf_note = "computed" if pf is not None else "non_finite"

            ret_on_init = (net_pnl / initial_balance_usd) * 100.0 if initial_balance_usd > 0.0 else 0.0
            sym_bh = bh_by_win[window].get(sym, 0.0)
            sym_map[sym] = SymbolPerformanceBreakdown(
                symbol=sym,
                total_trades=total,
                wins=wins,
                losses=losses,
                win_rate_pct=_safe_float(wr),
                profit_factor=_safe_optional_float(pf),
                profit_factor_note=pf_note,
                expectancy_usd=_safe_float(exp),
                gross_pnl_usd=_safe_float(gross_pnl),
                net_pnl_usd=_safe_float(net_pnl),
                total_fees_usd=_safe_float(fees),
                total_funding_usd=_safe_float(funding),
                return_on_initial_balance_pct=_safe_float(ret_on_init),
                buy_and_hold_return_pct=_safe_float(sym_bh),
                excess_vs_symbol_bh_pct=_safe_float(ret_on_init - sym_bh),
                by_entry_regime=by_regime,
            )
        out[window] = sym_map
    return out


def _compute_window_bh(
    dataset: dict[str, dict[str, Any]],
    *,
    symbols: Sequence[str],
    start_ts: int,
    end_ts: int,
) -> tuple[dict[str, float], float]:
    per_sym: dict[str, float] = {}
    for sym in symbols:
        c_1h = sorted(list((dataset[sym].get("candles") or {}).get("1h") or []), key=lambda c: c.timestamp_ms)
        by_ts = {c.timestamp_ms: c for c in c_1h}
        ts_list = [c.timestamp_ms for c in c_1h]
        val = _compute_buy_and_hold_pct(by_ts, ts_list, start_ts, end_ts)
        if val is not None and math.isfinite(val):
            per_sym[sym] = round(val, 4)
    port_bh = (sum(per_sym.values()) / len(per_sym)) if per_sym else 0.0
    return per_sym, round(port_bh, 4)


def _summarize_fold_suite(
    scheme: Literal["anchored_expanding", "rolling_window"],
    folds: Sequence[WalkForwardFoldResult],
) -> MultiFoldSuite:
    n = len(folds)
    reg_rets = [f.regime_filtered_oos.net_return_pct for f in folds]
    base_rets = [f.baseline_legacy_oos.net_return_pct for f in folds]
    summary = MultiFoldSummary(
        scheme=scheme,
        total_folds=n,
        regime_filtered_positive_oos_folds=sum(1 for r in reg_rets if r > 0.0),
        baseline_legacy_positive_oos_folds=sum(1 for r in base_rets if r > 0.0),
        regime_filtered_mean_oos_return_pct=round(sum(reg_rets) / n, 4) if n else 0.0,
        baseline_legacy_mean_oos_return_pct=round(sum(base_rets) / n, 4) if n else 0.0,
        regime_filtered_median_oos_return_pct=round(statistics.median(reg_rets), 4) if n else 0.0,
        baseline_legacy_median_oos_return_pct=round(statistics.median(base_rets), 4) if n else 0.0,
        regime_filtered_worst_oos_dd_pct=round(
            max((f.regime_filtered_oos.max_drawdown_pct for f in folds), default=0.0), 4
        ),
        baseline_legacy_worst_oos_dd_pct=round(
            max((f.baseline_legacy_oos.max_drawdown_pct for f in folds), default=0.0), 4
        ),
        regime_filtered_total_oos_trades=sum(f.regime_filtered_oos.total_trades for f in folds),
        baseline_legacy_total_oos_trades=sum(f.baseline_legacy_oos.total_trades for f in folds),
    )
    return MultiFoldSuite(scheme=scheme, folds=list(folds), summary=summary)


# ---------------------------------------------------------------------------
# Main Research Evaluation Orchestrator
# ---------------------------------------------------------------------------


def evaluate_ranging_walk_forward(
    dataset: dict[str, dict[str, Any]],
    *,
    symbols: Sequence[str] = DEFAULT_SYMBOLS,
    requested_days: int = 205,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_RESEARCH_TIMEFRAMES,
    end_time_utc_aligned: Optional[datetime] = None,
    train_ratio: float = 0.6,
    initial_balance_usd: float = 10_000.0,
    requested_leverage: float = 3.0,
    slippage_bps: float = 5.0,
    taker_fee_bps: float = 5.0,
    risk_config: Optional[RiskConfig] = None,
    n_folds: int = 4,
    oos_fold_bars: int = 720,
) -> RangingResearchReport:
    """Evaluate `regime_filtered`, `baseline_legacy`, and Buy & Hold on `dataset`."""
    target_symbols = [s.strip().upper() for s in symbols if s and s.strip()]
    if not target_symbols:
        raise ValueError("symbols must not be empty")

    cfg = risk_config if risk_config is not None else RiskConfig()
    ref_end = (
        _ensure_utc(end_time_utc_aligned)
        if end_time_utc_aligned is not None
        else datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    )

    provenance, eval_timestamps = build_dataset_provenance(
        dataset,
        symbols=target_symbols,
        requested_days=requested_days,
        timeframes=timeframes,
        end_time_utc_aligned=ref_end,
    )

    # 1. Primary 60/40 Walk-Forward (both profiles via run_detailed)
    primary_reports: dict[str, BacktestReport] = {}
    primary_telemetries: dict[str, BacktestTelemetry] = {}
    enriched_trades_by_profile: dict[str, list[EnrichedTradeRecord]] = {}
    boundary_by_profile: dict[str, SplitBoundaryDisclosure] = {}

    for profile, trailing in (("baseline_legacy", False), ("regime_filtered", True)):
        bt = WalkForwardBacktester(
            risk_config=cfg,
            initial_balance_usd=initial_balance_usd,
            slippage_bps=slippage_bps,
            taker_fee_bps=taker_fee_bps,
            requested_leverage=requested_leverage,
            train_ratio=train_ratio,
            strategy_profile=profile,  # type: ignore[arg-type]
            enable_trailing_stop=trailing,
        )
        rep, tel = bt.run_detailed(dataset, symbols=target_symbols)
        primary_reports[profile] = rep
        primary_telemetries[profile] = tel
        enriched = _enrich_trades(tel)
        enriched_trades_by_profile[profile] = enriched
        crossed = [t for t in enriched if t.crossed_split_boundary]
        boundary_by_profile[profile] = SplitBoundaryDisclosure(
            split_ts_ms=tel.split_ts_ms,
            split_utc=tel.split_utc,
            boundary_rule=(
                "WalkForwardBacktester assigns realized trade PnL to in_sample when "
                "closed_at_utc <= split_utc and to out_of_sample when closed_at_utc > split_utc; "
                "pre-split unrealized MTM is already reflected in in_sample equity."
            ),
            crossed_trade_count=len(crossed),
            crossed_trade_ids=[t.trade_id for t in crossed],
            crossed_realized_pnl_usd=round(sum(t.realized_pnl_usd for t in crossed), 4),
        )

    ref_tel = primary_telemetries["regime_filtered"]
    split_idx = ref_tel.split_idx
    overall_start_ts = ref_tel.eval_timestamps[0]
    overall_end_ts = ref_tel.eval_timestamps[-1]
    is_end_ts = ref_tel.eval_timestamps[split_idx - 1]
    oos_start_ts = ref_tel.eval_timestamps[split_idx]

    bh_sym_overall, bh_port_overall = _compute_window_bh(
        dataset, symbols=target_symbols, start_ts=overall_start_ts, end_ts=overall_end_ts
    )
    bh_sym_is, bh_port_is = _compute_window_bh(
        dataset, symbols=target_symbols, start_ts=overall_start_ts, end_ts=is_end_ts
    )
    bh_sym_oos, bh_port_oos = _compute_window_bh(
        dataset, symbols=target_symbols, start_ts=oos_start_ts, end_ts=overall_end_ts
    )
    bh_benchmark = BuyAndHoldBenchmark(
        per_symbol_overall_pct=bh_sym_overall,
        per_symbol_in_sample_pct=bh_sym_is,
        per_symbol_out_of_sample_pct=bh_sym_oos,
        portfolio_overall_pct=bh_port_overall,
        portfolio_in_sample_pct=bh_port_is,
        portfolio_out_of_sample_pct=bh_port_oos,
    )

    # 2. Bar-level Regime Exposure & Block/Veto Telemetry (from 60/40 run)
    reg_records = primary_telemetries["regime_filtered"].bar_records
    base_records = primary_telemetries["baseline_legacy"].bar_records

    portfolio_overall_reg = _summarize_bar_regimes(reg_records)
    portfolio_is_reg = _summarize_bar_regimes([r for r in reg_records if r.in_sample])
    portfolio_oos_reg = _summarize_bar_regimes([r for r in reg_records if not r.in_sample])

    per_symbol_exposure: dict[str, SymbolRegimeExposure] = {}
    for sym in target_symbols:
        sym_reg_recs = [r for r in reg_records if r.symbol == sym]
        sym_base_recs = [r for r in base_records if r.symbol == sym]
        per_symbol_exposure[sym] = SymbolRegimeExposure(
            symbol=sym,
            overall=_summarize_bar_regimes(sym_reg_recs),
            in_sample=_summarize_bar_regimes([r for r in sym_reg_recs if r.in_sample]),
            out_of_sample=_summarize_bar_regimes([r for r in sym_reg_recs if not r.in_sample]),
            profiles={
                "baseline_legacy": _summarize_profile_signals(sym_base_recs),
                "regime_filtered": _summarize_profile_signals(sym_reg_recs),
            },
        )

    regime_exposure = RegimeExposureAndBlocks(
        portfolio_overall=portfolio_overall_reg,
        portfolio_in_sample=portfolio_is_reg,
        portfolio_out_of_sample=portfolio_oos_reg,
        per_symbol=per_symbol_exposure,
        portfolio_profiles={
            "baseline_legacy": _summarize_profile_signals(base_records),
            "regime_filtered": _summarize_profile_signals(reg_records),
        },
    )

    # 3. Trade Regime Breakdown & Per-Symbol Attribution
    trade_regime_breakdown = {
        profile: _build_trade_regime_map(
            enriched_trades_by_profile[profile],
            initial_balance_usd=initial_balance_usd,
        )
        for profile in ("baseline_legacy", "regime_filtered")
    }
    per_symbol_attribution = {
        profile: _build_per_symbol_attribution(
            enriched_trades_by_profile[profile],
            symbols=target_symbols,
            initial_balance_usd=initial_balance_usd,
            bh=bh_benchmark,
        )
        for profile in ("baseline_legacy", "regime_filtered")
    }

    # 4. Multi-Fold Anchored Expanding & Rolling Window Walk-Forward Suites
    fold_windows = build_multi_fold_windows(
        eval_timestamps, n_folds=n_folds, oos_fold_bars=oos_fold_bars
    )
    suites: dict[str, MultiFoldSuite] = {}
    for scheme_key in ("anchored_expanding", "rolling_window"):
        fold_results: list[WalkForwardFoldResult] = []
        for idx, (win_start_idx, is_bars, oos_bars) in enumerate(
            fold_windows[scheme_key], start=1
        ):
            total_bars = is_bars + oos_bars
            win_end_idx = win_start_idx + total_bars - 1
            win_start_ts = eval_timestamps[win_start_idx]
            win_end_ts = eval_timestamps[win_end_idx]
            oos_start_ts_f = eval_timestamps[win_start_idx + is_bars]
            # Exact train_ratio so int(total_bars * ratio) == is_bars
            fold_train_ratio = min(0.9, max(0.1, (is_bars + 0.5) / total_bars))

            sliced = slice_dataset_for_window(
                dataset,
                symbols=target_symbols,
                start_ts=win_start_ts,
                end_ts=win_end_ts,
                warmup_1h_bars=_WARMUP_1H_BARS,
            )

            fold_reps: dict[str, BacktestReport] = {}
            fold_tels: dict[str, BacktestTelemetry] = {}
            fold_enriched: dict[str, list[EnrichedTradeRecord]] = {}
            for profile, trailing in (("baseline_legacy", False), ("regime_filtered", True)):
                f_bt = WalkForwardBacktester(
                    risk_config=cfg,
                    initial_balance_usd=initial_balance_usd,
                    slippage_bps=slippage_bps,
                    taker_fee_bps=taker_fee_bps,
                    requested_leverage=requested_leverage,
                    train_ratio=fold_train_ratio,
                    strategy_profile=profile,  # type: ignore[arg-type]
                    enable_trailing_stop=trailing,
                )
                f_rep, f_tel = f_bt.run_detailed(sliced, symbols=target_symbols)
                fold_reps[profile] = f_rep
                fold_tels[profile] = f_tel
                fold_enriched[profile] = _enrich_trades(f_tel)

            oos_recs = [r for r in fold_tels["regime_filtered"].bar_records if not r.in_sample]
            oos_bar_reg = _summarize_bar_regimes(oos_recs)
            sym_oos_bh, port_oos_bh = _compute_window_bh(
                dataset,
                symbols=target_symbols,
                start_ts=oos_start_ts_f,
                end_ts=win_end_ts,
            )

            reg_oos_rng = [
                t
                for t in fold_enriched["regime_filtered"]
                if t.exit_window == "out_of_sample" and t.entry_regime_1h == "ranging"
            ]
            base_oos_rng = [
                t
                for t in fold_enriched["baseline_legacy"]
                if t.exit_window == "out_of_sample" and t.entry_regime_1h == "ranging"
            ]

            fold_results.append(
                WalkForwardFoldResult(
                    fold_index=idx,
                    scheme=scheme_key,
                    is_start_utc=fold_reps["regime_filtered"].in_sample.start_utc,
                    is_end_utc=fold_reps["regime_filtered"].in_sample.end_utc,
                    oos_start_utc=fold_reps["regime_filtered"].out_of_sample.start_utc,
                    oos_end_utc=fold_reps["regime_filtered"].out_of_sample.end_utc,
                    is_bars=fold_reps["regime_filtered"].in_sample.bars_evaluated,
                    oos_bars=fold_reps["regime_filtered"].out_of_sample.bars_evaluated,
                    oos_ranging_bar_pct=oos_bar_reg.bar_regime_pct.get("ranging", 0.0),
                    oos_trending_bar_pct=oos_bar_reg.bar_regime_pct.get("trending", 0.0),
                    oos_volatile_chop_bar_pct=oos_bar_reg.bar_regime_pct.get("volatile_chop", 0.0),
                    buy_and_hold_oos_pct=port_oos_bh,
                    per_symbol_oos_bh_pct=sym_oos_bh,
                    regime_filtered_oos=fold_reps["regime_filtered"].out_of_sample,
                    baseline_legacy_oos=fold_reps["baseline_legacy"].out_of_sample,
                    regime_filtered_oos_ranging_trades=len(reg_oos_rng),
                    regime_filtered_oos_ranging_pnl_usd=round(
                        sum(t.realized_pnl_usd for t in reg_oos_rng), 4
                    ),
                    baseline_legacy_oos_ranging_trades=len(base_oos_rng),
                    baseline_legacy_oos_ranging_pnl_usd=round(
                        sum(t.realized_pnl_usd for t in base_oos_rng), 4
                    ),
                )
            )
        suites[scheme_key] = _summarize_fold_suite(scheme_key, fold_results)

    metadata = ResearchMetadata(
        generated_at_utc=datetime.now(timezone.utc),
        symbols=target_symbols,
        timeframes=list(timeframes),
        requested_days=requested_days,
        train_ratio=train_ratio,
        initial_balance_usd=initial_balance_usd,
        requested_leverage=requested_leverage,
        slippage_bps=slippage_bps,
        taker_fee_bps=taker_fee_bps,
        trailing_stop_policy={"regime_filtered": True, "baseline_legacy": False},
    )

    limitations = [
        "Hyperliquid public /info API tidak menyediakan histori L2 orderbook maupun snapshot posisi whale historis; "
        "backtest memakai synthetic neutral orderbook (imbalance_ratio=0.0, spread_bps=1.0) dan whales=[]. "
        "Modul sinyal whale dan AI Desk belum teruji historis sampai R2 (--watch --ws SQLite) mengumpulkan data live.",
        "Hyperliquid membatasi candleSnapshot hingga ~5.000 bar per interval (15m ~= 52,08 hari, 1h ~= 208,33 hari). "
        "Timeframe 15m dikeluarkan secara sadar pada riset 180+ hari agar tidak mengkontaminasi OOS saja.",
        "Likuidasi isolated memakai Maintenance Margin Rate statis 0.5%; bursa nyata memakai tiered MMR dan biaya likuidasi tambahan.",
        "Atribusi trade In-Sample vs Out-of-Sample di WalkForwardBacktester memakai closed_at_utc <= split_utc, "
        "sementara kurva ekuitas bar-by-bar mencatat unrealized MTM sebelum dan sesudah split secara berkelanjutan.",
        "Nol perubahan logika strategi/RiskGate dan nol tuning parameter pada data Out-of-Sample dilakukan dalam riset ini.",
    ]

    return RangingResearchReport(
        metadata=metadata,
        dataset_provenance=provenance,
        primary_walk_forward_60_40=PrimaryWalkForwardSection(
            split_timestamp_utc=ref_tel.split_utc,
            buy_and_hold=bh_benchmark,
            profiles=primary_reports,
            boundary_disclosure=boundary_by_profile,
        ),
        multi_fold_walk_forward=MultiFoldWalkForwardSection(
            anchored_expanding=suites["anchored_expanding"],
            rolling_window=suites["rolling_window"],
        ),
        regime_exposure_and_blocks=regime_exposure,
        trade_regime_breakdown=trade_regime_breakdown,
        per_symbol_attribution=per_symbol_attribution,
        trades=enriched_trades_by_profile,
        limitations_and_disclosures=limitations,
    )


# ---------------------------------------------------------------------------
# Indonesian Technical Report Generator (Brutally Honest, Unsoftened)
# ---------------------------------------------------------------------------


def _fmt_pf(pf: Optional[float], note: str) -> str:
    if pf is None:
        return f"N/A ({note})"
    return f"{pf:.2f}"


def _fmt_ratio(val: Optional[float]) -> str:
    if val is None:
        return "N/A"
    return f"{val:+.2f}"


def render_indonesian_report_markdown(report: RangingResearchReport) -> str:
    """Render a crisp, critical, honest Bahasa Indonesia technical report."""
    meta = report.metadata
    prov = report.dataset_provenance
    pwf = report.primary_walk_forward_60_40
    reg_rep = pwf.profiles["regime_filtered"]
    base_rep = pwf.profiles["baseline_legacy"]
    bh = pwf.buy_and_hold

    reg_oos = reg_rep.out_of_sample
    base_oos = base_rep.out_of_sample
    reg_is = reg_rep.in_sample
    base_is = base_rep.in_sample
    reg_all = reg_rep.overall
    base_all = base_rep.overall

    lines: list[str] = []
    lines.append("# Laporan Riset & Benchmark Walk-Forward 180+ Hari (`1h+4h`) — Analisis Rezim `ranging`")
    lines.append("")
    lines.append(
        f"- **Dibuat (UTC)**: `{meta.generated_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}` | "
        f"**Simbol**: `{', '.join(meta.symbols)}` | **Timeframe**: `{','.join(meta.timeframes)}`"
    )
    lines.append(
        f"- **Rentang Evaluasi Aktual**: `{prov.eval_start_utc.strftime('%Y-%m-%d %H:%M UTC')}` s.d. "
        f"`{prov.eval_end_utc.strftime('%Y-%m-%d %H:%M UTC')}` "
        f"(**{prov.eval_bars_union} bar 1h / {prov.eval_days_span:.2f} hari**; target >= 180 hari: "
        f"**{'TERPENUHI' if prov.meets_180d_requirement else 'TIDAK TERPENUHI'}**)"
    )
    lines.append(
        f"- **Kepatuhan Integritas**: `PAPER_TRADING_ONLY={meta.paper_trading_only}`, "
        f"`LIVE_EXECUTION_HARD_DISABLED={meta.live_execution_hard_disabled}`, "
        f"`strategy_logic_modified={meta.strategy_logic_modified}`, "
        f"`oos_parameter_tuning_performed={meta.oos_parameter_tuning_performed}`, "
        f"`zero_fabricated_candles={prov.zero_fabricated_candles}`"
    )
    lines.append("")

    # 1. Ringkasan Eksekutif & Putusan Jujur
    lines.append("## 1. Ringkasan Eksekutif & Putusan Jujur")
    lines.append("")

    oos_profitable_reg = reg_oos.net_return_pct > 0.0 and reg_oos.expectancy_usd > 0.0
    if not oos_profitable_reg:
        if reg_oos.net_return_pct > base_oos.net_return_pct and reg_oos.net_return_pct > bh.portfolio_out_of_sample_pct:
            verdict_head = (
                "**PUTUSAN JUJUR: EDGE BELUM TERBUKTI (NEGATIF OOS — SEKADAR KALAH LEBIH SEDIKIT). "
                "TIDAK LAYAK EKSEKUSI LIVE (`PAPER ONLY`).**"
            )
        else:
            verdict_head = (
                "**PUTUSAN JUJUR: GAGAL / EXPECTANCY OOS NEGATIF. "
                "TIDAK LAYAK EKSEKUSI LIVE (`PAPER ONLY`).**"
            )
    else:
        verdict_head = (
            "**PUTUSAN JUJUR: OOS POSITIF, NAMUN WAJIB CEK STABILITAS MULTI-FOLD, SAMPLE SIZE, "
            "DAN KETERBATASAN DATA L2/WHALE (`PAPER ONLY`).**"
        )
    lines.append(verdict_head)
    lines.append("")
    lines.append(
        f"- **`regime_filtered` (OOS 40%)**: Net Return **`{reg_oos.net_return_pct:+.2f}%`**, "
        f"Trades **{reg_oos.total_trades}** (`{reg_oos.wins}W/{reg_oos.losses}L`, WR `{reg_oos.win_rate_pct:.1f}%`), "
        f"PF **`{_fmt_pf(reg_oos.profit_factor, reg_oos.profit_factor_note)}`**, "
        f"Expectancy **`${reg_oos.expectancy_usd:+.2f}/trade`**, "
        f"Sharpe `{_fmt_ratio(reg_oos.sharpe_ratio)}`, Sortino `{_fmt_ratio(reg_oos.sortino_ratio)}`, "
        f"MaxDD **`{reg_oos.max_drawdown_pct:.2f}%`**, Fees `${reg_oos.total_fees_usd:.2f}`, "
        f"Funding `${reg_oos.total_funding_usd:+.2f}`, Excess vs B&H `{reg_oos.excess_return_vs_bh_pct:+.2f}%`."
    )
    lines.append(
        f"- **`baseline_legacy` (OOS 40%)**: Net Return **`{base_oos.net_return_pct:+.2f}%`**, "
        f"Trades **{base_oos.total_trades}** (`{base_oos.wins}W/{base_oos.losses}L`, WR `{base_oos.win_rate_pct:.1f}%`), "
        f"PF **`{_fmt_pf(base_oos.profit_factor, base_oos.profit_factor_note)}`**, "
        f"Expectancy **`${base_oos.expectancy_usd:+.2f}/trade`**, "
        f"Sharpe `{_fmt_ratio(base_oos.sharpe_ratio)}`, Sortino `{_fmt_ratio(base_oos.sortino_ratio)}`, "
        f"MaxDD **`{base_oos.max_drawdown_pct:.2f}%`**, Fees `${base_oos.total_fees_usd:.2f}`, "
        f"Funding `${base_oos.total_funding_usd:+.2f}`, Excess vs B&H `{base_oos.excess_return_vs_bh_pct:+.2f}%`."
    )
    lines.append(
        f"- **Buy & Hold Equal-Weighted (`{', '.join(meta.symbols)}`)**: "
        f"IS `{bh.portfolio_in_sample_pct:+.2f}%` | OOS **`{bh.portfolio_out_of_sample_pct:+.2f}%`** | "
        f"Overall `{bh.portfolio_overall_pct:+.2f}%`."
    )
    if reg_oos.warnings:
        lines.append(f"- **Peringatan Sampel OOS (`regime_filtered`)**: `{'; '.join(reg_oos.warnings)}`")
    if base_oos.warnings:
        lines.append(f"- **Peringatan Sampel OOS (`baseline_legacy`)**: `{'; '.join(base_oos.warnings)}`")
    lines.append("")

    # 2. Metodologi & Provenance Data
    lines.append("## 2. Metodologi, Provenance Data & Batas API Hyperliquid")
    lines.append("")
    lines.append(
        f"Data ditarik sekali langsung dari Hyperliquid Public `/info` (`candleSnapshot` + `fundingHistory`) "
        f"dengan `end_time_utc` sejajar jam `{prov.end_time_utc_aligned.strftime('%Y-%m-%d %H:%M UTC')}`, "
        f"`--days {prov.requested_days}`, timeframe **`1h,4h`**, modal awal `${meta.initial_balance_usd:,.2f}`, "
        f"leverage request `{meta.requested_leverage:.1f}x`, slippage `{meta.slippage_bps:.1f} bps`/sisi, "
        f"taker fee `{meta.taker_fee_bps:.1f} bps`/sisi, dan trailing stop `regime_filtered=True` vs `baseline_legacy=False`."
    )
    lines.append("")
    lines.append(
        "- **Mengapa `15m` dikeluarkan**: Hyperliquid membatasi `candleSnapshot` pada ~5.000 bar per interval "
        "(untuk `15m` hanya ~52,08 hari). Jika `15m` dimasukkan pada rentang 205 hari, jendela In-Sample awal tidak "
        "punya data `15m` sedangkan jendela Out-of-Sample terakhir punya data `15m` — kontaminasi struktural antar-split."
    )
    lines.append(
        "- **Batas gulir `1h` Hyperliquid**: Kapasitas `1h` adalah ~5.000 bar (~208,33 hari). Meminta `--days 205` "
        "memberikan ~4.920 bar `1h` (~80 bar di bawah batas gulir) dan setelah dikurangi warmup 55 bar 1h menghasilkan "
        f"**{prov.eval_bars_union} bar evaluasi** (**{prov.eval_days_span:.2f} hari**), tanpa memalsukan satu pun candle."
    )
    lines.append("")
    lines.append("| Simbol | Bar 1h | Awal 1h (UTC) | Akhir 1h (UTC) | Gap 1h | Bar 4h (Warmup) | Titik Funding |")
    lines.append("| :--- | ---: | :--- | :--- | ---: | ---: | ---: |")
    for sym in meta.symbols:
        cov = prov.per_symbol[sym]
        f1 = cov.candles_1h_first_utc.strftime("%Y-%m-%d %H:%M") if cov.candles_1h_first_utc else "N/A"
        l1 = cov.candles_1h_last_utc.strftime("%Y-%m-%d %H:%M") if cov.candles_1h_last_utc else "N/A"
        lines.append(
            f"| {sym} | {cov.candles_1h_count} | {f1} | {l1} | "
            f"{cov.candles_1h_missing_hour_gaps} ({cov.candles_1h_missing_hours_total}h) | "
            f"{cov.candles_4h_count} ({cov.candles_4h_warmup_count} pre) | {cov.funding_count} |"
        )
    lines.append("")

    # 3. Benchmark Walk-Forward Utama (60/40)
    lines.append("## 3. Benchmark Walk-Forward Utama (Split 60/40: In-Sample vs Out-of-Sample vs Overall)")
    lines.append("")
    lines.append(
        f"Batas split kronologis (`train_ratio={meta.train_ratio:.2f}`): "
        f"`{pwf.split_timestamp_utc.strftime('%Y-%m-%d %H:%M UTC')}` "
        f"(IS `{reg_is.bars_evaluated}` bar, OOS `{reg_oos.bars_evaluated}` bar)."
    )
    lines.append("")
    lines.append(
        "| Window | Profil | Trades (W/L) | WR% | PF | Expectancy | Net Return | Sharpe | Sortino | MaxDD | Fees | Funding | B&H | Excess vs B&H |"
    )
    lines.append(
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    )
    rows_60_40 = [
        ("In-Sample (60%)", "baseline_legacy", base_is),
        ("In-Sample (60%)", "regime_filtered", reg_is),
        ("Out-of-Sample (40%)", "baseline_legacy", base_oos),
        ("Out-of-Sample (40%)", "regime_filtered", reg_oos),
        ("Overall (100%)", "baseline_legacy", base_all),
        ("Overall (100%)", "regime_filtered", reg_all),
    ]
    for w_label, p_label, m in rows_60_40:
        lines.append(
            f"| {w_label} | `{p_label}` | {m.total_trades} ({m.wins}/{m.losses}) | "
            f"{m.win_rate_pct:.1f}% | {_fmt_pf(m.profit_factor, m.profit_factor_note)} | "
            f"${m.expectancy_usd:+.2f} | {m.net_return_pct:+.2f}% | "
            f"{_fmt_ratio(m.sharpe_ratio)} | {_fmt_ratio(m.sortino_ratio)} | "
            f"{m.max_drawdown_pct:.2f}% | ${m.total_fees_usd:.2f} | ${m.total_funding_usd:+.2f} | "
            f"{m.buy_and_hold_return_pct:+.2f}% | {m.excess_return_vs_bh_pct:+.2f}% |"
        )
    lines.append("")
    for p_label in ("baseline_legacy", "regime_filtered"):
        bd = pwf.boundary_disclosure[p_label]
        lines.append(
            f"- **Trade Lintas Batas Split (`{p_label}`)**: `{bd.crossed_trade_count}` trade dibuka di IS dan "
            f"ditutup di OOS (realized PnL `${bd.crossed_realized_pnl_usd:+.2f}`, masuk ke bucket OOS sesuai aturan `closed_at_utc > split_utc`; "
            f"IDs: `{', '.join(bd.crossed_trade_ids) if bd.crossed_trade_ids else 'tidak ada'}`)."
        )
    lines.append("")

    # 4. Bedah Mendalam Rezim `ranging` vs Non-Ranging
    lines.append("## 4. Bedah Mendalam Rezim `ranging` vs Non-Ranging (`trending`, `volatile_chop`)")
    lines.append("")
    exp = report.regime_exposure_and_blocks
    lines.append("### 4.1 Distribusi Waktu Pasar (% Bar `1h`)")
    lines.append("")
    lines.append("| Cakupan | Bars | `ranging` | `trending` | `volatile_chop` | `unknown` |")
    lines.append("| :--- | ---: | ---: | ---: | ---: | ---: |")
    for label, br in [
        ("Portofolio Overall", exp.portfolio_overall),
        ("Portofolio In-Sample", exp.portfolio_in_sample),
        ("Portofolio Out-of-Sample", exp.portfolio_out_of_sample),
    ]:
        lines.append(
            f"| {label} | {br.bars_evaluated} | {br.bar_regime_pct.get('ranging', 0.0):.2f}% ({br.bar_regime_counts.get('ranging', 0)}) | "
            f"{br.bar_regime_pct.get('trending', 0.0):.2f}% ({br.bar_regime_counts.get('trending', 0)}) | "
            f"{br.bar_regime_pct.get('volatile_chop', 0.0):.2f}% ({br.bar_regime_counts.get('volatile_chop', 0)}) | "
            f"{br.bar_regime_pct.get('unknown', 0.0):.2f}% ({br.bar_regime_counts.get('unknown', 0)}) |"
        )
    for sym in meta.symbols:
        br = exp.per_symbol[sym].overall
        lines.append(
            f"| `{sym}` Overall | {br.bars_evaluated} | {br.bar_regime_pct.get('ranging', 0.0):.2f}% ({br.bar_regime_counts.get('ranging', 0)}) | "
            f"{br.bar_regime_pct.get('trending', 0.0):.2f}% ({br.bar_regime_counts.get('trending', 0)}) | "
            f"{br.bar_regime_pct.get('volatile_chop', 0.0):.2f}% ({br.bar_regime_counts.get('volatile_chop', 0)}) | "
            f"{br.bar_regime_pct.get('unknown', 0.0):.2f}% ({br.bar_regime_counts.get('unknown', 0)}) |"
        )
    lines.append("")

    lines.append("### 4.2 Mekanisme Filter & Alasan Blokir/Veto di Rezim `ranging`")
    lines.append("")
    lines.append(
        "Pada `regime_filtered` (`custom/engine/ai_desk.py`), `classify_market_regime` melabeli bar sebagai `ranging` "
        "bila `adx_14 < 18.0` atau `efficiency_ratio_20 < 0.20`. Syarat `regime_passes` menuntut `regime_1h == 'trending'` "
        "atau (`adx_4h >= 25.0 and adx_1h >= 20.0 and er_1h >= 0.24`). Karena bar `ranging` selalu gagal pada kondisi "
        "tersebut, `regime_filtered` menandai flag `Regime filter blocked chop/range` dan memblokir entry (`PASS`), "
        "serta Bear Skeptic menambah `skeptic_ranging_veto` bila `adx_1h < 18.0 and er_1h < 0.20`. "
        "Perhatikan pula bahwa pengecekan `htf_mtf_non_alignment` dievaluasi sebelum `elif not regime_passes`, "
        "sehingga banyak bar `ranging` tercatat `analyst_block_reason='htf_mtf_non_alignment'` sekaligus `regime_filter_blocked=True`."
    )
    lines.append("")
    p_reg_sig = exp.portfolio_profiles["regime_filtered"]
    p_base_sig = exp.portfolio_profiles["baseline_legacy"]
    lines.append(
        f"- **`regime_filtered` di bar `ranging`** ({p_reg_sig.in_ranging_bars_evaluated} bar-simbol, "
        f"{p_reg_sig.in_ranging_skipped_open_position} skip krn posisi masih terbuka): "
        f"Analyst `PASS`={p_reg_sig.in_ranging_signals_pass}, `regime_filter_blocked`={p_reg_sig.in_ranging_regime_filter_blocked}, "
        f"Approved entries=**{p_reg_sig.in_ranging_approved_entries}**. "
        f"Rincian alasan Analyst `PASS` saat `ranging`: `{p_reg_sig.in_ranging_analyst_block_reasons}`."
    )
    lines.append(
        f"- **`baseline_legacy` di bar `ranging`** ({p_base_sig.in_ranging_bars_evaluated} bar-simbol, "
        f"{p_base_sig.in_ranging_skipped_open_position} skip krn posisi masih terbuka): "
        f"Analyst LONG={p_base_sig.in_ranging_signals_long}, SHORT={p_base_sig.in_ranging_signals_short}, "
        f"PASS={p_base_sig.in_ranging_signals_pass}, Skeptic VETO={p_base_sig.in_ranging_skeptic_vetoes}, "
        f"RiskGate reject={p_base_sig.in_ranging_risk_gate_rejections}, "
        f"Approved entries=**{p_base_sig.in_ranging_approved_entries}**."
    )
    lines.append(
        f"- **Penolakan RiskGate keseluruhan (`regime_filtered` / `baseline_legacy`)**: "
        f"`{p_reg_sig.risk_gate_rejection_categories}` / `{p_base_sig.risk_gate_rejection_categories}`."
    )
    lines.append("")

    lines.append("### 4.3 Performa Trade Berdasarkan Rezim Entry (`ranging` vs `trending` vs `volatile_chop` vs `non_ranging`)")
    lines.append("")
    for window_key, window_title in (
        ("overall", "Overall (100%)"),
        ("in_sample", "In-Sample (60%)"),
        ("out_of_sample", "Out-of-Sample (40%)"),
    ):
        lines.append(f"**{window_title}**")
        lines.append("")
        lines.append(
            "| Profil | Rezim Entry | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Fees | Avg Hold | Realized DD$ | Share Gross Loss |"
        )
        lines.append(
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
        )
        for p_label in ("baseline_legacy", "regime_filtered"):
            b_map = report.trade_regime_breakdown[p_label][window_key]
            for b_key in ("ranging", "trending", "volatile_chop", "non_ranging"):
                b = b_map[b_key]
                gls = f"{b.gross_loss_share_pct:.1f}%" if b.gross_loss_share_pct is not None else "N/A"
                lines.append(
                    f"| `{p_label}` | `{b_key}` | {b.total_trades} ({b.wins}/{b.losses}) | "
                    f"{b.win_rate_pct:.1f}% | {_fmt_pf(b.profit_factor, b.profit_factor_note)} | "
                    f"${b.expectancy_usd:+.2f} | ${b.net_pnl_usd:+.2f} | ${b.total_fees_usd:.2f} | "
                    f"{b.avg_holding_hours:.1f}h | ${b.realized_curve_max_dd_usd:.2f} | {gls} |"
                )
        lines.append("")

    # 5. Atribusi Per-Simbol
    lines.append("## 5. Atribusi Per-Simbol (`BTC`, `ETH`, `SOL`)")
    lines.append("")
    lines.append(
        "_Catatan: modal awal `$10,000` dipakai bersama lintas 3 simbol oleh PaperTrader; "
        "`Ret on Init Cap%` adalah `Net PnL simbol / $10,000` untuk melihat kontribusi dolar aktual tiap simbol terhadap portofolio._"
    )
    lines.append("")
    for window_key, window_title in (
        ("out_of_sample", "Out-of-Sample (40%)"),
        ("in_sample", "In-Sample (60%)"),
        ("overall", "Overall (100%)"),
    ):
        lines.append(f"**{window_title}**")
        lines.append("")
        lines.append(
            "| Profil | Simbol | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Ret on Init Cap | Sym B&H | `ranging` PnL (Trades) | `non_ranging` PnL (Trades) |"
        )
        lines.append(
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
        )
        for p_label in ("baseline_legacy", "regime_filtered"):
            s_map = report.per_symbol_attribution[p_label][window_key]
            for sym in meta.symbols:
                sp = s_map[sym]
                rng_b = sp.by_entry_regime["ranging"]
                nrng_b = sp.by_entry_regime["non_ranging"]
                lines.append(
                    f"| `{p_label}` | {sym} | {sp.total_trades} ({sp.wins}/{sp.losses}) | "
                    f"{sp.win_rate_pct:.1f}% | {_fmt_pf(sp.profit_factor, sp.profit_factor_note)} | "
                    f"${sp.expectancy_usd:+.2f} | ${sp.net_pnl_usd:+.2f} | {sp.return_on_initial_balance_pct:+.2f}% | "
                    f"{sp.buy_and_hold_return_pct:+.2f}% | ${rng_b.net_pnl_usd:+.2f} ({rng_b.total_trades}) | "
                    f"${nrng_b.net_pnl_usd:+.2f} ({nrng_b.total_trades}) |"
                )
        lines.append("")

    # 6. Multi-Fold Walk-Forward
    lines.append("## 6. Uji Stabilitas Multi-Fold Walk-Forward (Anchored Expanding & Rolling Window)")
    lines.append("")
    for suite_key, suite_title in (
        ("anchored_expanding", "6.1 Anchored Expanding Folds"),
        ("rolling_window", "6.2 Rolling Window Folds"),
    ):
        suite = getattr(report.multi_fold_walk_forward, suite_key)
        sm = suite.summary
        lines.append(f"### {suite_title}")
        lines.append("")
        lines.append(
            f"- **Ringkasan (`{sm.total_folds}` fold)**: "
            f"`regime_filtered` OOS positif **{sm.regime_filtered_positive_oos_folds}/{sm.total_folds}** "
            f"(mean `{sm.regime_filtered_mean_oos_return_pct:+.2f}%`, median `{sm.regime_filtered_median_oos_return_pct:+.2f}%`, "
            f"worst MaxDD `{sm.regime_filtered_worst_oos_dd_pct:.2f}%`, total OOS trades `{sm.regime_filtered_total_oos_trades}`) vs "
            f"`baseline_legacy` OOS positif **{sm.baseline_legacy_positive_oos_folds}/{sm.total_folds}** "
            f"(mean `{sm.baseline_legacy_mean_oos_return_pct:+.2f}%`, median `{sm.baseline_legacy_median_oos_return_pct:+.2f}%`, "
            f"worst MaxDD `{sm.baseline_legacy_worst_oos_dd_pct:.2f}%`, total OOS trades `{sm.baseline_legacy_total_oos_trades}`)."
        )
        lines.append("")
        lines.append(
            "| Fold | OOS Range (UTC) | Bars (IS/OOS) | OOS `ranging%` | B&H OOS | "
            "`regime_filtered` OOS (Ret / PF / Sharpe / DD / Trades) | "
            "`baseline_legacy` OOS (Ret / PF / Sharpe / DD / Trades [rng]) |"
        )
        lines.append("| ---: | :--- | ---: | ---: | ---: | :--- | :--- |")
        for f in suite.folds:
            ro = f.regime_filtered_oos
            bo = f.baseline_legacy_oos
            lines.append(
                f"| {f.fold_index} | `{f.oos_start_utc.strftime('%Y-%m-%d')}..{f.oos_end_utc.strftime('%Y-%m-%d')}` | "
                f"{f.is_bars}/{f.oos_bars} | {f.oos_ranging_bar_pct:.1f}% | {f.buy_and_hold_oos_pct:+.2f}% | "
                f"{ro.net_return_pct:+.2f}% / {_fmt_pf(ro.profit_factor, ro.profit_factor_note)} / "
                f"{_fmt_ratio(ro.sharpe_ratio)} / {ro.max_drawdown_pct:.2f}% / {ro.total_trades} | "
                f"{bo.net_return_pct:+.2f}% / {_fmt_pf(bo.profit_factor, bo.profit_factor_note)} / "
                f"{_fmt_ratio(bo.sharpe_ratio)} / {bo.max_drawdown_pct:.2f}% / {bo.total_trades} "
                f"[{f.baseline_legacy_oos_ranging_trades} rng: ${f.baseline_legacy_oos_ranging_pnl_usd:+.2f}] |"
            )
        lines.append("")

    # 7. Keterbatasan Struktural & Langkah Riset Selanjutnya
    lines.append("## 7. Keterbatasan Struktural & Langkah Riset Selanjutnya")
    lines.append("")
    for item in report.limitations_and_disclosures:
        lines.append(f"- {item}")
    lines.append(
        "- **Langkah Riset Berikutnya**: "
        "(1) Bangun jalur perekaman snapshot L2 & whale persisten ke SQLite lewat `--watch --ws` (Milestone R2) "
        "agar fitur whale & orderbook AI Desk dapat diuji secara historis tanpa bias; "
        "(2) Jika ingin mengeksploitasi rezim `ranging` yang mendominasi sebagian besar bar `1h`, rancang hipotesis "
        "*mean-reversion* terpisah dengan uji walk-forward baru (bukan men-tuning parameter di atas data OOS ini)."
    )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Dataset Cache Serialization & CLI Entrypoint
# ---------------------------------------------------------------------------


def save_dataset_json(dataset: dict[str, dict[str, Any]], path: Path) -> None:
    payload = {
        sym: {
            "candles": {
                tf: [c.model_dump(mode="json") for c in candles]
                for tf, candles in entry["candles"].items()
            },
            "funding": [f.model_dump(mode="json") for f in entry["funding"]],
        }
        for sym, entry in dataset.items()
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, allow_nan=False), encoding="utf-8")


def load_dataset_json(path: Path) -> dict[str, dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for sym, entry in raw.items():
        out[sym] = {
            "candles": {
                tf: [Candle.model_validate(item) for item in candles]
                for tf, candles in entry["candles"].items()
            },
            "funding": [FundingHistoryPoint.model_validate(f) for f in entry["funding"]],
        }
    return out


def run_and_save_ranging_research(
    *,
    symbols: Sequence[str] = DEFAULT_SYMBOLS,
    days: int = 205,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_RESEARCH_TIMEFRAMES,
    train_ratio: float = 0.6,
    initial_balance_usd: float = 10_000.0,
    leverage: float = 3.0,
    out_json: Path = DEFAULT_OUT_JSON,
    out_md: Path = DEFAULT_OUT_MD,
    save_dataset_path: Optional[Path] = None,
    load_dataset_path: Optional[Path] = None,
    end_time_utc_aligned: Optional[datetime] = None,
) -> RangingResearchReport:
    aligned_end = (
        _ensure_utc(end_time_utc_aligned)
        if end_time_utc_aligned is not None
        else datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    )
    if load_dataset_path is not None:
        dataset = load_dataset_json(load_dataset_path)
    else:
        dataset = fetch_backtest_dataset(
            symbols=symbols,
            days=days,
            timeframes=timeframes,
            end_time_utc=aligned_end,
        )
        if save_dataset_path is not None:
            save_dataset_json(dataset, save_dataset_path)

    report = evaluate_ranging_walk_forward(
        dataset,
        symbols=symbols,
        requested_days=days,
        timeframes=timeframes,
        end_time_utc_aligned=aligned_end,
        train_ratio=train_ratio,
        initial_balance_usd=initial_balance_usd,
        requested_leverage=leverage,
    )

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)

    # Validate strict JSON serialization (reject NaN/Inf)
    json_text = json.dumps(
        report.model_dump(mode="json"),
        indent=2,
        ensure_ascii=False,
        allow_nan=False,
    )
    out_json.write_text(json_text + "\n", encoding="utf-8")

    md_text = render_indonesian_report_markdown(report)
    out_md.write_text(md_text, encoding="utf-8")
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    assert PAPER_TRADING_ONLY is True and LIVE_EXECUTION_HARD_DISABLED is True
    parser = argparse.ArgumentParser(
        prog="python -m custom.research.walk_forward_ranging",
        description="180+d 1h+4h Walk-Forward & `ranging` Regime Benchmark (Paper Research Only).",
    )
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--days", type=int, default=205)
    parser.add_argument("--train-ratio", type=float, default=0.6)
    parser.add_argument("--initial-balance", type=float, default=10_000.0)
    parser.add_argument("--leverage", type=float, default=3.0)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    parser.add_argument("--save-dataset", type=Path, default=None)
    parser.add_argument("--load-dataset", type=Path, default=None)
    args = parser.parse_args(argv)

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        sys.stderr.write("Error: --symbols must contain at least one symbol.\n")
        return 2
    if args.days < 3:
        sys.stderr.write("Error: --days must be >= 3.\n")
        return 2
    if not math.isfinite(args.train_ratio) or not (0.1 <= args.train_ratio <= 0.9):
        sys.stderr.write("Error: --train-ratio must be in [0.1, 0.9].\n")
        return 2

    report = run_and_save_ranging_research(
        symbols=symbols,
        days=args.days,
        train_ratio=args.train_ratio,
        initial_balance_usd=args.initial_balance,
        leverage=args.leverage,
        out_json=args.out_json,
        out_md=args.out_md,
        save_dataset_path=args.save_dataset,
        load_dataset_path=args.load_dataset,
    )
    prov = report.dataset_provenance
    reg_oos = report.primary_walk_forward_60_40.profiles["regime_filtered"].out_of_sample
    base_oos = report.primary_walk_forward_60_40.profiles["baseline_legacy"].out_of_sample
    sys.stdout.write(
        f"[walk_forward_ranging] evaluated={prov.eval_bars_union} bars ({prov.eval_days_span:.2f}d), "
        f"regime_filtered OOS={reg_oos.net_return_pct:+.2f}% ({reg_oos.total_trades} trades), "
        f"baseline_legacy OOS={base_oos.net_return_pct:+.2f}% ({base_oos.total_trades} trades)\n"
        f"  JSON: {args.out_json}\n"
        f"  MD  : {args.out_md}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
