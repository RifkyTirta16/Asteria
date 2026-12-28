"""M6: compare two isolated simulations on one frozen Arena dataset, without promotion."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import Candle
from custom.engine.arena import (
    LOW_SAMPLE_TRADE_THRESHOLD,
    NO_AUTO_PROMOTION,
    PAPER_ARENA_ONLY,
    ArenaManifest,
    compute_dataset_hash,
)
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.models import BacktestSplitMetrics, RiskConfig
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.engine.regime_guard import POLICY, REQUIRED_BARS, RegimePolicy, entry_veto, valid_ohlc

_HOUR = TIMEFRAME_INTERVAL_MS["1h"]
_FOUR_HOURS = TIMEFRAME_INTERVAL_MS["4h"]


class _StudyStrictBaseModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class BlockedEntry(_StudyStrictBaseModel):
    symbol: str
    bar_close_utc: datetime
    regime_1h: str
    side: str
    reason: str


class StudyWindow(_StudyStrictBaseModel):
    baseline: BacktestSplitMetrics
    candidate: BacktestSplitMetrics
    delta_return_pp: float
    delta_drawdown_pp: float
    low_sample_size: bool
    market_counts: dict[str, int]
    veto_counts: dict[str, int]
    blocked_entries: list[BlockedEntry]


class RegimeStudy(_StudyStrictBaseModel):
    run_id: str
    dataset_hash: str
    assumptions_fingerprint: str
    symbols: list[str]
    baseline_profile: Literal["regime_filtered"] = "regime_filtered"
    policy: RegimePolicy
    in_sample: StudyWindow
    out_of_sample: StudyWindow
    paper_only: Literal[True] = True
    no_auto_promotion: Literal[True] = True


def _check_series(symbol: str, tf: str, bars: list[Candle]) -> None:
    interval = TIMEFRAME_INTERVAL_MS[tf]
    if not bars or any(
        bar.timestamp_ms % interval
        or not valid_ohlc(bar)
        or (i and bar.timestamp_ms - bars[i - 1].timestamp_ms != interval)
        for i, bar in enumerate(bars)
    ):
        raise ValueError(f"{symbol}: invalid or incomplete {tf} candles.")


def _validate_dataset(manifest: ArenaManifest, dataset: dict[str, dict[str, Any]]) -> None:
    """Reject gaps instead of interpreting missing observations as low activity."""
    if manifest.incomplete or manifest.data_gaps:
        raise ValueError("Incomplete Arena run. A continuous series is required.")
    if not manifest.matches_frozen_assumptions():
        raise ValueError("Frozen assumptions mismatch. Use a run with reproducible costs and split.")
    if (
        manifest.interval != "1h"
        or manifest.aux_timeframes != ["4h"]
        or manifest.funding_mode != "historical_hourly"
    ):
        raise ValueError("Expected hourly candles, 4h context and historical hourly funding.")
    if compute_dataset_hash(dataset, manifest.symbols) != manifest.dataset_hash:
        raise ValueError("Dataset hash mismatch.")

    start = int(datetime.fromisoformat(manifest.start_utc).timestamp() * 1000)
    end = int(datetime.fromisoformat(manifest.end_utc).timestamp() * 1000)
    for symbol in manifest.symbols:
        data = dataset[symbol]
        candles = data.get("candles", {})
        hourly = sorted(candles.get("1h", []), key=lambda c: c.timestamp_ms)
        context = sorted(candles.get("4h", []), key=lambda c: c.timestamp_ms)
        _check_series(symbol, "1h", hourly)
        _check_series(symbol, "4h", context)
        if (
            len(hourly) <= manifest.warmup_bars
            or hourly[manifest.warmup_bars].timestamp_ms != start
            or hourly[-1].timestamp_ms + _HOUR != end
        ):
            raise ValueError(f"{symbol}: mismatched evaluation window.")
        # Require 50 closed 4h candles at the first decision and full coverage thereafter.
        if (
            context[0].timestamp_ms + 50 * _FOUR_HOURS > start + _HOUR
            or context[-1].timestamp_ms + _FOUR_HOURS < end - end % _FOUR_HOURS
        ):
            raise ValueError(f"{symbol}: insufficient 4h coverage.")

        # Public funding timestamps may be a few milliseconds after the hour.
        # Buckets are used ONLY for completeness. Execution uses the original timestamps.
        funding = data.get("funding", [])
        hours = Counter(f.timestamp_ms // _HOUR for f in funding)
        if any(f.symbol != symbol for f in funding) or any(
            hours[t // _HOUR] != 1 for t in range(start - _HOUR, end, _HOUR)
        ):
            raise ValueError(f"{symbol}: missing, duplicate or mismatched hourly funding.")


def _market_counts(
    manifest: ArenaManifest, dataset: dict[str, dict[str, Any]], split_idx: int
) -> tuple[Counter[str], Counter[str]]:
    """Count all symbol-hours, including those without an eligible proposal."""
    development: Counter[str] = Counter()
    evaluation: Counter[str] = Counter()
    for symbol in manifest.symbols:
        rows = sorted(dataset[symbol]["candles"]["1h"], key=lambda c: c.timestamp_ms)
        for i in range(manifest.warmup_bars, len(rows)):
            window = development if i < manifest.warmup_bars + split_idx else evaluation
            reason = entry_veto(rows[i + 1 - REQUIRED_BARS : i + 1])
            window[reason or "normal"] += 1
    return development, evaluation


def _compare_window(
    base: BacktestSplitMetrics,
    candidate: BacktestSplitMetrics,
    blocked: list[BlockedEntry],
    counts: Counter[str],
) -> StudyWindow:
    if (base.start_utc, base.end_utc, base.bars_evaluated) != (
        candidate.start_utc,
        candidate.end_utc,
        candidate.bars_evaluated,
    ):
        raise ValueError("Study windows do not match.")
    return StudyWindow(
        baseline=base,
        candidate=candidate,
        delta_return_pp=round(candidate.net_return_pct - base.net_return_pct, 6),
        delta_drawdown_pp=round(candidate.max_drawdown_pct - base.max_drawdown_pct, 6),
        low_sample_size=min(base.total_trades, candidate.total_trades) < LOW_SAMPLE_TRADE_THRESHOLD,
        market_counts=dict(counts),
        veto_counts=dict(Counter(event.reason for event in blocked)),
        blocked_entries=blocked,
    )


def run_regime_study(manifest: ArenaManifest, dataset: dict[str, dict[str, Any]]) -> RegimeStudy:
    """Use M5's continuous walk-forward convention, costs and frozen account risk settings."""
    if not all(
        (
            PAPER_TRADING_ONLY,
            PAPER_COPILOT_ONLY,
            LIVE_EXECUTION_HARD_DISABLED,
            PAPER_ARENA_ONLY,
            NO_AUTO_PROMOTION,
            manifest.paper_only,
            manifest.no_auto_promotion,
        )
    ):
        raise ValueError("Paper-only Arena required.")
    _validate_dataset(manifest, dataset)
    settings = dict(
        risk_config=RiskConfig.model_validate(manifest.risk_config),
        initial_balance_usd=manifest.initial_balance_usd,
        slippage_bps=manifest.slippage_bps,
        taker_fee_bps=manifest.taker_fee_bps,
        requested_leverage=manifest.requested_leverage,
        train_ratio=manifest.train_ratio,
        warmup_bars=manifest.warmup_bars,
        strategy_profile="regime_filtered",
        close_open_at_end=True,
    )
    base = WalkForwardBacktester(**settings).run(dataset, symbols=manifest.symbols)
    candidate, telemetry = WalkForwardBacktester(**settings, entry_veto=entry_veto).run_detailed(
        dataset, symbols=manifest.symbols
    )
    if telemetry.split_utc != datetime.fromisoformat(manifest.split_utc):
        raise ValueError("Split differs from the frozen manifest.")

    blocked: dict[bool, list[BlockedEntry]] = {True: [], False: []}
    for rec in telemetry.bar_records:
        if rec.entry_veto_reason:
            blocked[rec.in_sample].append(
                BlockedEntry(
                    symbol=rec.symbol,
                    bar_close_utc=rec.bar_close_utc,
                    regime_1h=rec.regime_1h,
                    side=rec.proposal_side,
                    reason=rec.entry_veto_reason,
                )
            )
    development, evaluation = _market_counts(manifest, dataset, telemetry.split_idx)
    return RegimeStudy(
        run_id=manifest.run_id,
        dataset_hash=manifest.dataset_hash,
        assumptions_fingerprint=manifest.assumptions_fingerprint,
        symbols=manifest.symbols,
        policy=POLICY,
        in_sample=_compare_window(base.in_sample, candidate.in_sample, blocked[True], development),
        out_of_sample=_compare_window(
            base.out_of_sample, candidate.out_of_sample, blocked[False], evaluation
        ),
    )
