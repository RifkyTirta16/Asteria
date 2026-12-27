"""180+ Day 1h+4h Walk-Forward & `ranging` Regime Research Runner (R1).

Evaluates the existing deterministic `regime_filtered` (`trailing_stop=True`),
`baseline_legacy` (`trailing_stop=False`), and equal-weighted / per-symbol Buy & Hold
without modifying strategy decision logic, RiskGate rules, or tuning parameters on OOS.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from custom.data.collector import DEFAULT_SYMBOLS
from custom.data.historical import fetch_backtest_dataset
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS, TimeframeLiteral
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from custom.engine.models import BacktestReport, BacktestTelemetry, RiskConfig, _ensure_utc
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.research.ranging_markdown import render_indonesian_report_markdown
from custom.research.ranging_metrics import _REGIME_KEYS as _REGIME_KEYS
from custom.research.ranging_metrics import _TRADE_BUCKETS as _TRADE_BUCKETS
from custom.research.ranging_metrics import (
    _build_per_symbol_attribution,
    _build_trade_regime_map,
    _compute_window_bh,
    _enrich_trades,
    _ms_to_utc,
    _summarize_bar_regimes,
    _summarize_fold_suite,
    _summarize_profile_signals,
)
from custom.research.ranging_metrics import _compute_regime_trade_breakdown as _compute_regime_trade_breakdown
from custom.research.ranging_metrics import _filter_trades_for_window as _filter_trades_for_window
from custom.research.ranging_metrics import _safe_float as _safe_float
from custom.research.ranging_metrics import _safe_optional_float as _safe_optional_float
from custom.research.ranging_models import BarRegimeSummary as BarRegimeSummary
from custom.research.ranging_models import (
    BuyAndHoldBenchmark,
    DatasetProvenance,
    EnrichedTradeRecord,
    MultiFoldSuite,
    MultiFoldWalkForwardSection,
    PrimaryWalkForwardSection,
    RangingResearchReport,
    RegimeExposureAndBlocks,
    ResearchMetadata,
    SplitBoundaryDisclosure,
    SymbolDataCoverage,
    SymbolRegimeExposure,
    WalkForwardFoldResult,
)
from custom.research.ranging_models import MultiFoldSummary as MultiFoldSummary
from custom.research.ranging_models import ProfileSignalStats as ProfileSignalStats
from custom.research.ranging_models import RegimeTradeBreakdown as RegimeTradeBreakdown
from custom.research.ranging_models import SymbolPerformanceBreakdown as SymbolPerformanceBreakdown

_HOUR_MS = 3_600_000
_WARMUP_1H_BARS = 55
_WARMUP_4H_BARS = 60

DEFAULT_RESEARCH_TIMEFRAMES: tuple[TimeframeLiteral, ...] = ("1h", "4h")
DEFAULT_OUT_JSON = Path("custom/reports/walk_forward_ranging_180d.json")
DEFAULT_OUT_MD = Path("custom/reports/walk_forward_ranging_180d_report.md")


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
            sum(1 for c in c_4h if c.timestamp_ms < first_1h_ms) if first_1h_ms is not None else 0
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
    fold_windows = build_multi_fold_windows(eval_timestamps, n_folds=n_folds, oos_fold_bars=oos_fold_bars)
    suites: dict[str, MultiFoldSuite] = {}
    for scheme_key in ("anchored_expanding", "rolling_window"):
        fold_results: list[WalkForwardFoldResult] = []
        for idx, (win_start_idx, is_bars, oos_bars) in enumerate(fold_windows[scheme_key], start=1):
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


def save_dataset_json(dataset: dict[str, dict[str, Any]], path: Path) -> None:
    payload = {
        sym: {
            "candles": {
                tf: [c.model_dump(mode="json") for c in candles] for tf, candles in entry["candles"].items()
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
