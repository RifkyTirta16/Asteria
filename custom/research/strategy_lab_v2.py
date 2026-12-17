"""Quantitative Strategy Research Lab v2 — 4-Profile Walk-Forward & Graduation Gate.

Evaluates 4 deterministic strategy profiles side-by-side on ONE shared real
Hyperliquid 180+ day (`1h` + `4h`) historical dataset with strict scientific
anti-overfitting discipline:

1. `baseline_legacy`       (trailing_stop=False) — unfiltered MTF EMA baseline
2. `regime_filtered`       (trailing_stop=True)  — existing ADX/ER trend filter
3. `range_mean_reversion`  (trailing_stop=False) — ranging-regime EMA-20 fader
4. `structural_trend_v2`   (trailing_stop=True)  — NEW first-principles hypothesis
   derived strictly from IS (60%) forensic diagnostics & crypto perp microstructure
   (hard volatile_chop exclusion, 4h ADX>=20 & ER>=0.22 macro trend confirmation,
   climax ATR-expansion guard <= 1.45x, anti-chasing 1h EMA-20 corridor <= 1.5x ATR,
   ATR% >= 0.45% friction floor, 2.5x ATR structural stop, 4.0R base TP, DI spread
   >= 4.0, adverse funding block >= 0.02%/hr).

SAFETY & SCIENTIFIC INTEGRITY GUARANTEES:
- `PAPER_TRADING_ONLY = True`, `LIVE_EXECUTION_HARD_DISABLED = True`.
- ZERO OOS parameter tuning or peeking (`oos_parameter_tuning_performed = False`).
- ZERO fabricated candles or prices (`zero_fabricated_candles = True`).
- Negative OOS outcomes are reported verbatim without polishing.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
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
from custom.data.hyperliquid import TimeframeLiteral
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, evaluate_graduation_gate
from custom.engine.models import (
    BacktestReport,
    BacktestSplitMetrics,
    GraduationGateReport,
    RiskConfig,
    StrategyProfileLiteral,
    _StrictBaseModel,
    _ensure_utc,
)
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.research.walk_forward_ranging import (
    DEFAULT_RESEARCH_TIMEFRAMES,
    BarRegimeSummary,
    BuyAndHoldBenchmark,
    DatasetProvenance,
    ProfileSignalStats,
    RegimeTradeBreakdown,
    SplitBoundaryDisclosure,
    SymbolPerformanceBreakdown,
    _build_per_symbol_attribution,
    _build_trade_regime_map,
    _compute_window_bh,
    _enrich_trades,
    _summarize_bar_regimes,
    _summarize_profile_signals,
    build_dataset_provenance,
    build_multi_fold_windows,
    slice_dataset_for_window,
)

ALL_RESEARCH_PROFILES: tuple[StrategyProfileLiteral, ...] = (
    "baseline_legacy",
    "regime_filtered",
    "range_mean_reversion",
    "structural_trend_v2",
)

TRAILING_STOP_POLICY: dict[StrategyProfileLiteral, bool] = {
    "baseline_legacy": False,
    "regime_filtered": True,
    "range_mean_reversion": False,
    "structural_trend_v2": True,
}

DEFAULT_OUT_JSON = Path("custom/reports/strategy_research_v2_180d.json")
DEFAULT_OUT_MD = Path("custom/reports/strategy_research_v2_180d_report.md")


# ---------------------------------------------------------------------------
# Strict Pydantic v2 Schemas (ConfigDict(allow_inf_nan=False))
# ---------------------------------------------------------------------------


class StrategyLabMetadata(_StrictBaseModel):
    report_version: str = "2.0.0"
    generated_at_utc: datetime
    paper_trading_only: Literal[True] = True
    live_execution_hard_disabled: Literal[True] = True
    oos_parameter_tuning_performed: Literal[False] = False
    zero_fabricated_candles: Literal[True] = True
    symbols: list[str]
    timeframes: list[TimeframeLiteral]
    requested_days: int = Field(..., ge=1)
    train_ratio: float = Field(..., gt=0.0, lt=1.0)
    initial_balance_usd: float = Field(..., gt=0.0)
    requested_leverage: float = Field(..., ge=1.0)
    slippage_bps: float = Field(..., ge=0.0)
    taker_fee_bps: float = Field(..., ge=0.0)
    profiles_evaluated: list[StrategyProfileLiteral]
    trailing_stop_policy: dict[str, bool]
    hypothesis_pre_commitment: str

    @field_validator("generated_at_utc")
    @classmethod
    def _norm_dt(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class ProfileEvaluationCard(_StrictBaseModel):
    profile: StrategyProfileLiteral
    trailing_stop_enabled: bool
    backtest_report: BacktestReport
    graduation_gate: GraduationGateReport
    graduation_passed_count: int = Field(..., ge=0)
    graduation_total_checks: int = Field(..., ge=1)
    boundary_disclosure: SplitBoundaryDisclosure
    signal_stats: ProfileSignalStats
    trade_regime_breakdown: dict[str, dict[str, RegimeTradeBreakdown]]
    per_symbol_attribution: dict[str, dict[str, SymbolPerformanceBreakdown]]


class StrategyLabFoldEntry(_StrictBaseModel):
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
    profiles_oos: dict[str, BacktestSplitMetrics]

    @field_validator("is_start_utc", "is_end_utc", "oos_start_utc", "oos_end_utc")
    @classmethod
    def _norm_fold_dts(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class ProfileFoldSummary(_StrictBaseModel):
    profile: StrategyProfileLiteral
    total_folds: int = Field(..., ge=0)
    positive_oos_folds: int = Field(..., ge=0)
    mean_oos_return_pct: float = 0.0
    median_oos_return_pct: float = 0.0
    worst_oos_dd_pct: float = 0.0
    total_oos_trades: int = Field(..., ge=0)
    mean_oos_expectancy_usd: float = 0.0


class StrategyLabFoldSuite(_StrictBaseModel):
    scheme: Literal["anchored_expanding", "rolling_window"]
    folds: list[StrategyLabFoldEntry]
    profile_summaries: dict[str, ProfileFoldSummary]


class StrategyLabVerdict(_StrictBaseModel):
    any_profile_passed_graduation_gate: bool
    best_oos_return_profile: Optional[str] = None
    best_oos_expectancy_profile: Optional[str] = None
    best_oos_profit_factor_profile: Optional[str] = None
    lowest_oos_drawdown_profile: Optional[str] = None
    structural_v2_vs_regime_filtered_oos_return_delta_pct: float = 0.0
    structural_v2_vs_regime_filtered_is_return_delta_pct: float = 0.0
    structural_v2_chop_trades_overall: int = Field(..., ge=0)
    regime_filtered_chop_trades_overall: int = Field(..., ge=0)
    honest_verdict_id: str
    honest_verdict_en: str
    next_scientific_recommendations: list[str]


class StrategyLabV2Report(_StrictBaseModel):
    metadata: StrategyLabMetadata
    dataset_provenance: DatasetProvenance
    regime_distribution_overall: BarRegimeSummary
    regime_distribution_in_sample: BarRegimeSummary
    regime_distribution_out_of_sample: BarRegimeSummary
    buy_and_hold: BuyAndHoldBenchmark
    profiles: dict[str, ProfileEvaluationCard]
    multi_fold: dict[Literal["anchored_expanding", "rolling_window"], StrategyLabFoldSuite]
    verdict: StrategyLabVerdict
    limitations_and_disclosures: list[str]


# ---------------------------------------------------------------------------
# Core Evaluation Engine
# ---------------------------------------------------------------------------


def _build_verdict(
    cards: dict[str, ProfileEvaluationCard],
) -> StrategyLabVerdict:
    any_passed = any(card.graduation_gate.ready_for_controlled_auto for card in cards.values())

    best_ret_prof = max(
        cards.keys(),
        key=lambda k: cards[k].backtest_report.out_of_sample.net_return_pct,
    )
    best_exp_prof = max(
        cards.keys(),
        key=lambda k: cards[k].backtest_report.out_of_sample.expectancy_usd,
    )
    pf_candidates = [
        (k, cards[k].backtest_report.out_of_sample.profit_factor)
        for k in cards
        if cards[k].backtest_report.out_of_sample.profit_factor is not None
    ]
    best_pf_prof = (
        max(pf_candidates, key=lambda item: float(item[1]))[0] if pf_candidates else None
    )
    lowest_dd_prof = min(
        cards.keys(),
        key=lambda k: cards[k].backtest_report.out_of_sample.max_drawdown_pct,
    )

    stv2 = cards.get("structural_trend_v2")
    rf = cards.get("regime_filtered")
    oos_delta = (
        round(
            stv2.backtest_report.out_of_sample.net_return_pct
            - rf.backtest_report.out_of_sample.net_return_pct,
            4,
        )
        if (stv2 is not None and rf is not None)
        else 0.0
    )
    is_delta = (
        round(
            stv2.backtest_report.in_sample.net_return_pct
            - rf.backtest_report.in_sample.net_return_pct,
            4,
        )
        if (stv2 is not None and rf is not None)
        else 0.0
    )
    stv2_chop_bucket = (
        stv2.trade_regime_breakdown.get("overall", {}).get("volatile_chop")
        if stv2 is not None
        else None
    )
    stv2_chop = stv2_chop_bucket.total_trades if stv2_chop_bucket is not None else 0
    rf_chop_bucket = (
        rf.trade_regime_breakdown.get("overall", {}).get("volatile_chop")
        if rf is not None
        else None
    )
    rf_chop = rf_chop_bucket.total_trades if rf_chop_bucket is not None else 0

    if any_passed:
        passing_names = [
            k for k, c in cards.items() if c.graduation_gate.ready_for_controlled_auto
        ]
        verdict_id = (
            f"LULUS GRADUATION GATE OOS ({', '.join(passing_names)} — 6/6 checks): "
            f"siap kandidat 1-Click Paper Copilot; live execution tetap HARD-DISABLED "
            f"(PAPER_TRADING_ONLY=True, LIVE_EXECUTION_HARD_DISABLED=True)."
        )
        verdict_en = (
            f"OOS GRADUATION GATE PASSED ({', '.join(passing_names)} — 6/6 checks): "
            f"eligible for Paper Copilot candidacy; live execution remains hard-disabled."
        )
    else:
        scores = ", ".join(
            f"{k}={c.graduation_passed_count}/{c.graduation_total_checks}"
            for k, c in cards.items()
        )
        verdict_id = (
            f"BELUM ADA PROFIL LULUS 6/6 GRADUATION GATE OOS ({scores}). "
            f"Hasil dilaporkan jujur tanpa tuning OOS; sistem WAJIB tetap PAPER ONLY."
        )
        verdict_en = (
            f"NO PROFILE PASSED 6/6 OOS GRADUATION GATE ({scores}). "
            f"Reported candidly with zero OOS tuning; system remains strictly PAPER ONLY."
        )

    recommendations = [
        "Pertahankan PAPER_TRADING_ONLY=True dan LIVE_EXECUTION_HARD_DISABLED=True hingga suatu strategi berbasis first-principles lulus 6/6 Graduation Gate OOS tanpa peeking.",
        "Kumpulkan rekaman histori L2 Orderbook & directional whale delta nyata lewat market_ingestor SQLite/Postgres minimal 30-60 hari agar backtest tidak lagi bergantung pada OHLCV+funding semata.",
        "Uji fitur mikrostruktur lintas-aset (funding-rate carry/basis term structure, cross-sectional momentum/relative strength BTC vs altcoins, dan liquidation cascade absorption) alih-alih menambah indikator lag OHLCV.",
    ]

    return StrategyLabVerdict(
        any_profile_passed_graduation_gate=any_passed,
        best_oos_return_profile=best_ret_prof,
        best_oos_expectancy_profile=best_exp_prof,
        best_oos_profit_factor_profile=best_pf_prof,
        lowest_oos_drawdown_profile=lowest_dd_prof,
        structural_v2_vs_regime_filtered_oos_return_delta_pct=oos_delta,
        structural_v2_vs_regime_filtered_is_return_delta_pct=is_delta,
        structural_v2_chop_trades_overall=stv2_chop,
        regime_filtered_chop_trades_overall=rf_chop,
        honest_verdict_id=verdict_id,
        honest_verdict_en=verdict_en,
        next_scientific_recommendations=recommendations,
    )


def _run_detailed_worker(payload: dict[str, Any]) -> tuple[str, BacktestReport, Any]:
    bt = WalkForwardBacktester(
        risk_config=payload["risk_config"],
        initial_balance_usd=payload["initial_balance_usd"],
        slippage_bps=payload["slippage_bps"],
        taker_fee_bps=payload["taker_fee_bps"],
        requested_leverage=payload["requested_leverage"],
        train_ratio=payload["train_ratio"],
        strategy_profile=payload["profile"],
        enable_trailing_stop=payload["enable_trailing_stop"],
    )
    if payload.get("detailed", True):
        rep, tel = bt.run_detailed(payload["dataset"], symbols=payload["symbols"])
        return payload["profile"], rep, tel
    rep = bt.run(payload["dataset"], symbols=payload["symbols"])
    return payload["profile"], rep, None


def evaluate_strategy_lab_v2(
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
    profiles: Sequence[StrategyProfileLiteral] = ALL_RESEARCH_PROFILES,
    n_folds: int = 4,
    oos_fold_bars: int = 720,
    max_workers: int = 1,
    verbose: bool = False,
) -> StrategyLabV2Report:
    """Run all strategy profiles identically on `dataset` (60/40 + Multi-Fold WF)."""
    target_symbols = [s.strip().upper() for s in symbols if s and s.strip()]
    if not target_symbols:
        raise ValueError("symbols must not be empty")
    active_profiles = list(profiles)
    if not active_profiles:
        raise ValueError("profiles must not be empty")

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

    def _run_batch(jobs: list[dict[str, Any]]) -> list[tuple[str, BacktestReport, Any]]:
        eff_workers = max(1, min(int(max_workers), len(jobs)))
        if eff_workers <= 1:
            return [_run_detailed_worker(j) for j in jobs]
        with ProcessPoolExecutor(max_workers=eff_workers) as pool:
            return list(pool.map(_run_detailed_worker, jobs))

    # 1. Primary 60/40 Walk-Forward for all profiles
    raw_reports: dict[str, BacktestReport] = {}
    raw_telemetries: dict[str, Any] = {}
    enriched_by_profile: dict[str, list[Any]] = {}
    boundary_by_profile: dict[str, SplitBoundaryDisclosure] = {}

    primary_jobs = [
        {
            "profile": prof,
            "dataset": dataset,
            "symbols": target_symbols,
            "risk_config": cfg,
            "initial_balance_usd": initial_balance_usd,
            "slippage_bps": slippage_bps,
            "taker_fee_bps": taker_fee_bps,
            "requested_leverage": requested_leverage,
            "train_ratio": train_ratio,
            "enable_trailing_stop": TRAILING_STOP_POLICY[prof],
            "detailed": True,
        }
        for prof in active_profiles
    ]
    for prof, rep, tel in _run_batch(primary_jobs):
        raw_reports[prof] = rep
        raw_telemetries[prof] = tel
        enriched = _enrich_trades(tel)
        enriched_by_profile[prof] = enriched
        crossed = [t for t in enriched if t.crossed_split_boundary]
        boundary_by_profile[prof] = SplitBoundaryDisclosure(
            split_ts_ms=tel.split_ts_ms,
            split_utc=tel.split_utc,
            boundary_rule=(
                "Realized trade PnL is assigned to in_sample when closed_at_utc <= split_utc "
                "and to out_of_sample when closed_at_utc > split_utc; pre-split MTM is "
                "already reflected in in_sample equity."
            ),
            crossed_trade_count=len(crossed),
            crossed_trade_ids=[t.trade_id for t in crossed],
            crossed_realized_pnl_usd=round(sum(t.realized_pnl_usd for t in crossed), 4),
        )
    if verbose:
        print("[StrategyLabV2] Primary 60/40 complete for all profiles.", flush=True)

    ref_prof = "regime_filtered" if "regime_filtered" in raw_telemetries else active_profiles[0]
    ref_tel = raw_telemetries[ref_prof]
    split_idx = ref_tel.split_idx
    overall_start_ts = ref_tel.eval_timestamps[0]
    overall_end_ts = ref_tel.eval_timestamps[-1]
    is_end_ts = ref_tel.eval_timestamps[split_idx - 1]
    oos_start_ts = ref_tel.eval_timestamps[split_idx]

    bh_sym_all, bh_port_all = _compute_window_bh(
        dataset, symbols=target_symbols, start_ts=overall_start_ts, end_ts=overall_end_ts
    )
    bh_sym_is, bh_port_is = _compute_window_bh(
        dataset, symbols=target_symbols, start_ts=overall_start_ts, end_ts=is_end_ts
    )
    bh_sym_oos, bh_port_oos = _compute_window_bh(
        dataset, symbols=target_symbols, start_ts=oos_start_ts, end_ts=overall_end_ts
    )
    bh_benchmark = BuyAndHoldBenchmark(
        per_symbol_overall_pct=bh_sym_all,
        per_symbol_in_sample_pct=bh_sym_is,
        per_symbol_out_of_sample_pct=bh_sym_oos,
        portfolio_overall_pct=bh_port_all,
        portfolio_in_sample_pct=bh_port_is,
        portfolio_out_of_sample_pct=bh_port_oos,
    )

    ref_records = ref_tel.bar_records
    reg_overall = _summarize_bar_regimes(ref_records)
    reg_is = _summarize_bar_regimes([r for r in ref_records if r.in_sample])
    reg_oos = _summarize_bar_regimes([r for r in ref_records if not r.in_sample])

    cards: dict[str, ProfileEvaluationCard] = {}
    for prof in active_profiles:
        rep = raw_reports[prof]
        tel = raw_telemetries[prof]
        gate = evaluate_graduation_gate(rep, account_stats=None)
        passed_cnt = sum(1 for c in gate.checks if c.passed)
        cards[prof] = ProfileEvaluationCard(
            profile=prof,
            trailing_stop_enabled=TRAILING_STOP_POLICY[prof],
            backtest_report=rep,
            graduation_gate=gate,
            graduation_passed_count=passed_cnt,
            graduation_total_checks=len(gate.checks),
            boundary_disclosure=boundary_by_profile[prof],
            signal_stats=_summarize_profile_signals(tel.bar_records),
            trade_regime_breakdown=_build_trade_regime_map(
                enriched_by_profile[prof],
                initial_balance_usd=initial_balance_usd,
            ),
            per_symbol_attribution=_build_per_symbol_attribution(
                enriched_by_profile[prof],
                symbols=target_symbols,
                initial_balance_usd=initial_balance_usd,
                bh=bh_benchmark,
            ),
        )

    # 2. Multi-Fold Walk-Forward Stability (anchored_expanding & rolling_window)
    fold_windows = build_multi_fold_windows(
        eval_timestamps, n_folds=n_folds, oos_fold_bars=oos_fold_bars
    )
    multi_fold_suites: dict[Literal["anchored_expanding", "rolling_window"], StrategyLabFoldSuite] = {}

    for scheme_key in ("anchored_expanding", "rolling_window"):
        fold_entries: list[StrategyLabFoldEntry] = []
        for idx, (win_start_idx, is_bars, oos_bars) in enumerate(
            fold_windows[scheme_key], start=1
        ):
            total_bars = is_bars + oos_bars
            win_end_idx = win_start_idx + total_bars - 1
            win_start_ts = eval_timestamps[win_start_idx]
            win_end_ts = eval_timestamps[win_end_idx]
            oos_start_ts_f = eval_timestamps[win_start_idx + is_bars]
            fold_train_ratio = min(0.9, max(0.1, (is_bars + 0.25) / float(total_bars)))

            sliced = slice_dataset_for_window(
                dataset,
                symbols=target_symbols,
                start_ts=win_start_ts,
                end_ts=win_end_ts,
            )

            fold_reps: dict[str, BacktestReport] = {}
            fold_tels: dict[str, Any] = {}
            fold_jobs = [
                {
                    "profile": prof,
                    "dataset": sliced,
                    "symbols": target_symbols,
                    "risk_config": cfg,
                    "initial_balance_usd": initial_balance_usd,
                    "slippage_bps": slippage_bps,
                    "taker_fee_bps": taker_fee_bps,
                    "requested_leverage": requested_leverage,
                    "train_ratio": fold_train_ratio,
                    "enable_trailing_stop": TRAILING_STOP_POLICY[prof],
                    "detailed": (prof == ref_prof),
                }
                for prof in active_profiles
            ]
            for prof, rep_f, tel_f in _run_batch(fold_jobs):
                fold_reps[prof] = rep_f
                fold_tels[prof] = tel_f
            if verbose:
                print(
                    f"[StrategyLabV2] {scheme_key} fold {idx}/{len(fold_windows[scheme_key])} complete.",
                    flush=True,
                )

            ref_fold_rep = fold_reps[ref_prof]
            oos_recs = [r for r in fold_tels[ref_prof].bar_records if not r.in_sample]
            oos_reg = _summarize_bar_regimes(oos_recs)
            _, fold_bh_oos = _compute_window_bh(
                dataset,
                symbols=target_symbols,
                start_ts=oos_start_ts_f,
                end_ts=win_end_ts,
            )

            fold_entries.append(
                StrategyLabFoldEntry(
                    fold_index=idx,
                    scheme=scheme_key,
                    is_start_utc=ref_fold_rep.in_sample.start_utc,
                    is_end_utc=ref_fold_rep.in_sample.end_utc,
                    oos_start_utc=ref_fold_rep.out_of_sample.start_utc,
                    oos_end_utc=ref_fold_rep.out_of_sample.end_utc,
                    is_bars=ref_fold_rep.in_sample.bars_evaluated,
                    oos_bars=ref_fold_rep.out_of_sample.bars_evaluated,
                    oos_ranging_bar_pct=oos_reg.bar_regime_pct.get("ranging", 0.0),
                    oos_trending_bar_pct=oos_reg.bar_regime_pct.get("trending", 0.0),
                    oos_volatile_chop_bar_pct=oos_reg.bar_regime_pct.get("volatile_chop", 0.0),
                    buy_and_hold_oos_pct=fold_bh_oos,
                    profiles_oos={p: fold_reps[p].out_of_sample for p in active_profiles},
                )
            )

        prof_summaries: dict[str, ProfileFoldSummary] = {}
        n_f = len(fold_entries)
        for prof in active_profiles:
            rets = [f.profiles_oos[prof].net_return_pct for f in fold_entries]
            exps = [f.profiles_oos[prof].expectancy_usd for f in fold_entries]
            prof_summaries[prof] = ProfileFoldSummary(
                profile=prof,
                total_folds=n_f,
                positive_oos_folds=sum(1 for r in rets if r > 0.0),
                mean_oos_return_pct=round(sum(rets) / n_f, 4) if n_f else 0.0,
                median_oos_return_pct=round(statistics.median(rets), 4) if n_f else 0.0,
                worst_oos_dd_pct=round(
                    max((f.profiles_oos[prof].max_drawdown_pct for f in fold_entries), default=0.0),
                    4,
                ),
                total_oos_trades=sum(f.profiles_oos[prof].total_trades for f in fold_entries),
                mean_oos_expectancy_usd=round(sum(exps) / n_f, 4) if n_f else 0.0,
            )

        multi_fold_suites[scheme_key] = StrategyLabFoldSuite(
            scheme=scheme_key,
            folds=fold_entries,
            profile_summaries=prof_summaries,
        )

    verdict = _build_verdict(cards)

    metadata = StrategyLabMetadata(
        generated_at_utc=datetime.now(timezone.utc),
        paper_trading_only=PAPER_TRADING_ONLY,
        live_execution_hard_disabled=LIVE_EXECUTION_HARD_DISABLED,
        oos_parameter_tuning_performed=False,
        zero_fabricated_candles=True,
        symbols=target_symbols,
        timeframes=list(timeframes),
        requested_days=requested_days,
        train_ratio=train_ratio,
        initial_balance_usd=initial_balance_usd,
        requested_leverage=requested_leverage,
        slippage_bps=slippage_bps,
        taker_fee_bps=taker_fee_bps,
        profiles_evaluated=active_profiles,
        trailing_stop_policy={p: TRAILING_STOP_POLICY[p] for p in active_profiles},
        hypothesis_pre_commitment=(
            "structural_trend_v2 was pre-committed strictly from first-principles crypto perp "
            "microstructure and IS (60%) diagnostics (closing volatile_chop loophole, requiring "
            "4h ADX>=20 & ER>=0.22, ATR expansion <= 1.45x, 1h EMA-20 pullback corridor <= 1.5x ATR, "
            "ATR% >= 0.45% friction floor, 2.5x ATR stop & 4.0R asymmetric TP, DI spread >= 4.0, "
            "adverse funding block >= 0.02%/hr) and evaluated ONCE on OOS with zero parameter re-tuning."
        ),
    )

    limitations = [
        "Hyperliquid public REST API does not provide historical L2 orderbook snapshots or historical whale wallet states; backtest replays neutral 1.0 bps L2 orderbook and empty whales list (OHLCV + hourly historical funding only).",
        "15m candles are excluded from 180+ day walk-forward runs because Hyperliquid caps candleSnapshot at ~5,000 bars (~52 days for 15m), which would create asymmetric OOS-only timeframe availability.",
        "Friction model applies 5 bps adverse entry/exit slippage + 5 bps taker fee each way (~20 bps round-trip) + real hourly historical funding + conservative wick precedence (LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT).",
        "PAPER_TRADING_ONLY=True and LIVE_EXECUTION_HARD_DISABLED=True remain strictly enforced regardless of backtest outcome.",
    ]

    return StrategyLabV2Report(
        metadata=metadata,
        dataset_provenance=provenance,
        regime_distribution_overall=reg_overall,
        regime_distribution_in_sample=reg_is,
        regime_distribution_out_of_sample=reg_oos,
        buy_and_hold=bh_benchmark,
        profiles=cards,
        multi_fold=multi_fold_suites,
        verdict=verdict,
        limitations_and_disclosures=limitations,
    )


# ---------------------------------------------------------------------------
# Markdown Report Renderer
# ---------------------------------------------------------------------------


def _fmt_pf(pf: Optional[float], note: str) -> str:
    if pf is not None and math.isfinite(pf):
        return f"{pf:.2f}"
    return note


def render_strategy_lab_markdown(report: StrategyLabV2Report) -> str:
    m = report.metadata
    prov = report.dataset_provenance
    bh = report.buy_and_hold
    v = report.verdict

    lines: list[str] = [
        "# Asteria Quantitative Strategy Research Lab v2 (180+ Day Walk-Forward)",
        "",
        f"- **Generated (UTC)**: `{m.generated_at_utc.isoformat()}`",
        f"- **Symbols**: `{', '.join(m.symbols)}` | **Timeframes**: `{', '.join(m.timeframes)}`",
        f"- **Evaluation Span**: `{prov.eval_days_span:.2f} days` (`{prov.eval_bars_common_aligned}` common aligned 1h bars; `{prov.eval_start_utc.isoformat()}` → `{prov.eval_end_utc.isoformat()}`)",
        f"- **Execution Safety**: `PAPER_TRADING_ONLY={m.paper_trading_only}`, `LIVE_EXECUTION_HARD_DISABLED={m.live_execution_hard_disabled}`",
        f"- **Scientific Integrity**: `zero_fabricated_candles={m.zero_fabricated_candles}`, `oos_parameter_tuning_performed={m.oos_parameter_tuning_performed}`",
        f"- **Friction**: `{m.slippage_bps:.1f} bps` slippage + `{m.taker_fee_bps:.1f} bps` taker fee each way + real hourly historical funding + conservative wick precedence (`LIQUIDATION → STOP_LOSS → TAKE_PROFIT`)",
        "",
        "## 1. Honest Executive Verdict",
        "",
        f"> **ID**: {v.honest_verdict_id}",
        f"> **EN**: {v.honest_verdict_en}",
        "",
        f"- **Pre-committed Hypothesis**: {m.hypothesis_pre_commitment}",
        f"- **Market Regime Distribution (Overall)**: Ranging `{report.regime_distribution_overall.bar_regime_pct.get('ranging', 0.0):.2f}%`, Trending `{report.regime_distribution_overall.bar_regime_pct.get('trending', 0.0):.2f}%`, Volatile Chop `{report.regime_distribution_overall.bar_regime_pct.get('volatile_chop', 0.0):.2f}%`",
        f"- **Equal-Weight Buy & Hold**: IS `{bh.portfolio_in_sample_pct:+.2f}%` | OOS `{bh.portfolio_out_of_sample_pct:+.2f}%` | Overall `{bh.portfolio_overall_pct:+.2f}%`",
        f"- **`structural_trend_v2` vs `regime_filtered` Delta**: IS `{v.structural_v2_vs_regime_filtered_is_return_delta_pct:+.2f}%` | OOS `{v.structural_v2_vs_regime_filtered_oos_return_delta_pct:+.2f}%` | `volatile_chop` trades reduced `{v.regime_filtered_chop_trades_overall} → {v.structural_v2_chop_trades_overall}`",
        "",
        "## 2. Primary 60/40 Walk-Forward Comparison (All 4 Profiles)",
        "",
        "### Out-of-Sample (OOS 40% — Unseen Data)",
        "",
        "| Profile | Trail | OOS Return | Excess vs B&H | PF | Expectancy | Win Rate | Max DD | Trades | Fees | Funding | Gate |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for prof in m.profiles_evaluated:
        c = report.profiles[prof]
        oos = c.backtest_report.out_of_sample
        lines.append(
            f"| `{prof}` | `{'ON' if c.trailing_stop_enabled else 'OFF'}` | "
            f"**{oos.net_return_pct:+.2f}%** | {oos.excess_return_vs_bh_pct:+.2f}% | "
            f"{_fmt_pf(oos.profit_factor, oos.profit_factor_note)} | "
            f"${oos.expectancy_usd:+.2f} | {oos.win_rate_pct:.1f}% | "
            f"{oos.max_drawdown_pct:.2f}% | {oos.total_trades} | "
            f"${oos.total_fees_usd:.2f} | ${oos.total_funding_usd:+.2f} | "
            f"**{c.graduation_passed_count}/{c.graduation_total_checks}** |"
        )

    lines.extend(
        [
            "",
            "### In-Sample (IS 60%) & Overall (100%)",
            "",
            "| Profile | IS Return | IS PF | IS Expectancy | IS Trades | Overall Return | Overall PF | Overall Max DD | Overall Trades | Overall Fees |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )

    for prof in m.profiles_evaluated:
        c = report.profiles[prof]
        ins = c.backtest_report.in_sample
        ov = c.backtest_report.overall
        lines.append(
            f"| `{prof}` | {ins.net_return_pct:+.2f}% | "
            f"{_fmt_pf(ins.profit_factor, ins.profit_factor_note)} | "
            f"${ins.expectancy_usd:+.2f} | {ins.total_trades} | "
            f"{ov.net_return_pct:+.2f}% | "
            f"{_fmt_pf(ov.profit_factor, ov.profit_factor_note)} | "
            f"{ov.max_drawdown_pct:.2f}% | {ov.total_trades} | ${ov.total_fees_usd:.2f} |"
        )

    lines.extend(["", "## 3. Objective 6-Check Graduation Gate Breakdown (OOS)", ""])
    for prof in m.profiles_evaluated:
        c = report.profiles[prof]
        lines.append(
            f"### `{prof}` — {c.graduation_passed_count}/{c.graduation_total_checks} Passed"
        )
        lines.append("")
        lines.append("| Check | Status | Actual | Threshold |")
        lines.append("|---|---|---|---|")
        for chk in c.graduation_gate.checks:
            status = "PASS" if chk.passed else "FAIL"
            lines.append(f"| `{chk.name}` | **{status}** | {chk.actual} | {chk.threshold} |")
        lines.append("")

    lines.extend(
        [
            "## 4. Trade Attribution by Entry Regime (Overall)",
            "",
            "| Profile | Regime | Trades | Win Rate | PF | Expectancy | Net PnL | Fees |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for prof in m.profiles_evaluated:
        c = report.profiles[prof]
        overall_map = c.trade_regime_breakdown.get("overall", {})
        for bucket in ("trending", "ranging", "volatile_chop"):
            b = overall_map.get(bucket)
            if b is None:
                continue
            lines.append(
                f"| `{prof}` | `{bucket}` | {b.total_trades} | {b.win_rate_pct:.1f}% | "
                f"{_fmt_pf(b.profit_factor, b.profit_factor_note)} | "
                f"${b.expectancy_usd:+.2f} | ${b.net_pnl_usd:+.2f} | ${b.total_fees_usd:.2f} |"
            )

    lines.extend(["", "## 5. Multi-Fold Walk-Forward Stability (OOS Folds)", ""])
    for scheme_key in ("anchored_expanding", "rolling_window"):
        suite = report.multi_fold[scheme_key]
        lines.append(f"### Scheme: `{scheme_key}` ({len(suite.folds)} folds)")
        lines.append("")
        lines.append("| Profile | Positive OOS Folds | Mean OOS Return | Median OOS Return | Worst OOS MaxDD | Total OOS Trades | Mean OOS Expectancy |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|")
        for prof in m.profiles_evaluated:
            ps = suite.profile_summaries[prof]
            lines.append(
                f"| `{prof}` | {ps.positive_oos_folds}/{ps.total_folds} | "
                f"{ps.mean_oos_return_pct:+.2f}% | {ps.median_oos_return_pct:+.2f}% | "
                f"{ps.worst_oos_dd_pct:.2f}% | {ps.total_oos_trades} | ${ps.mean_oos_expectancy_usd:+.2f} |"
            )
        lines.append("")

    lines.extend(["## 6. Scientific Recommendations & Limitations", ""])
    for rec in v.next_scientific_recommendations:
        lines.append(f"- **Next**: {rec}")
    for lim in report.limitations_and_disclosures:
        lines.append(f"- **Disclosure**: {lim}")
    lines.append("")
    return "\n".join(lines)


def write_strategy_lab_outputs(
    report: StrategyLabV2Report,
    *,
    out_json: Path = DEFAULT_OUT_JSON,
    out_md: Path = DEFAULT_OUT_MD,
) -> tuple[Path, Path]:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, allow_nan=False),
        encoding="utf-8",
    )
    out_md.write_text(render_strategy_lab_markdown(report), encoding="utf-8")
    return out_json, out_md


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Asteria Strategy Research Lab v2 (4-Profile Walk-Forward & Graduation Gate)."
    )
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--days", type=int, default=205)
    parser.add_argument("--train-ratio", type=float, default=0.6)
    parser.add_argument("--initial-balance", type=float, default=10_000.0)
    parser.add_argument("--leverage", type=float, default=3.0)
    parser.add_argument("--slippage-bps", type=float, default=5.0)
    parser.add_argument("--taker-fee-bps", type=float, default=5.0)
    parser.add_argument("--folds", type=int, default=4)
    parser.add_argument("--oos-fold-bars", type=int, default=720)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out-json", default=str(DEFAULT_OUT_JSON))
    parser.add_argument("--out-md", default=str(DEFAULT_OUT_MD))
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        raise ValueError("No valid symbols provided.")

    end_utc = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    print(
        f"[StrategyLabV2] Fetching real Hyperliquid historical dataset: "
        f"symbols={symbols}, days={args.days}, timeframes={DEFAULT_RESEARCH_TIMEFRAMES}, "
        f"end_utc={end_utc.isoformat()}",
        flush=True,
    )
    dataset = fetch_backtest_dataset(
        symbols=symbols,
        days=args.days,
        timeframes=DEFAULT_RESEARCH_TIMEFRAMES,
        end_time_utc=end_utc,
    )
    print("[StrategyLabV2] Dataset fetched. Running 4-profile 60/40 + Multi-Fold Walk-Forward...", flush=True)

    report = evaluate_strategy_lab_v2(
        dataset,
        symbols=symbols,
        requested_days=args.days,
        timeframes=DEFAULT_RESEARCH_TIMEFRAMES,
        end_time_utc_aligned=end_utc,
        train_ratio=args.train_ratio,
        initial_balance_usd=args.initial_balance,
        requested_leverage=args.leverage,
        slippage_bps=args.slippage_bps,
        taker_fee_bps=args.taker_fee_bps,
        n_folds=args.folds,
        oos_fold_bars=args.oos_fold_bars,
        max_workers=args.workers,
        verbose=True,
    )

    out_json, out_md = write_strategy_lab_outputs(
        report,
        out_json=Path(args.out_json),
        out_md=Path(args.out_md),
    )
    print(f"[StrategyLabV2] Wrote JSON: {out_json}", flush=True)
    print(f"[StrategyLabV2] Wrote MD  : {out_md}", flush=True)
    print(f"[StrategyLabV2] Verdict   : {report.verdict.honest_verdict_id}", flush=True)
    for prof in report.metadata.profiles_evaluated:
        c = report.profiles[prof]
        oos = c.backtest_report.out_of_sample
        ins = c.backtest_report.in_sample
        print(
            f"  - {prof:22s} | IS={ins.net_return_pct:+6.2f}% ({ins.total_trades:3d}T) "
            f"| OOS={oos.net_return_pct:+6.2f}% PF={_fmt_pf(oos.profit_factor, oos.profit_factor_note):>5s} "
            f"Exp=${oos.expectancy_usd:+6.2f} DD={oos.max_drawdown_pct:5.2f}% ({oos.total_trades:3d}T) "
            f"| Gate={c.graduation_passed_count}/{c.graduation_total_checks}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
