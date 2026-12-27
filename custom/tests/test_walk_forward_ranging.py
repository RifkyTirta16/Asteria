"""Offline unit tests for Milestone M1: `--timeframes`, Sharpe/Sortino, telemetry parity,
multi-fold walk-forward slicing, `ranging` regime breakdown, and strict Indonesian reporting.
"""

from __future__ import annotations

import copy
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from custom import cli
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.engine.backtester import (
    WalkForwardBacktester,
    _build_split_metrics,
    _compute_sharpe_and_sortino,
)
from custom.engine.models import (
    BacktestBarDecisionRecord,
    BacktestSplitMetrics,
    BacktestTelemetry,
    BacktestTradeEntryMeta,
)
from custom.integration import mcp_server
from custom.research.walk_forward_ranging import (
    BarRegimeSummary,
    RangingResearchReport,
    RegimeTradeBreakdown,
    ResearchMetadata,
    build_multi_fold_windows,
    evaluate_ranging_walk_forward,
    render_indonesian_report_markdown,
    run_and_save_ranging_research,
    slice_dataset_for_window,
)


def _reject_non_finite(constant: str) -> Any:
    raise ValueError(f"Non-finite JSON constant disallowed: {constant}")


def _build_multi_regime_dataset(
    *,
    symbols: tuple[str, ...] = ("BTC", "ETH", "SOL"),
    n_1h_bars: int = 320,
    gap_at_index: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Build deterministic multi-regime (trending + sawtooth ranging + chop) 1h+4h dataset."""
    hour_ms = 3_600_000
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % (4 * hour_ms))
    dataset: dict[str, dict[str, Any]] = {}

    for s_idx, sym in enumerate(symbols):
        base_scale = 100.0 * (s_idx + 1)
        prices_1h: list[float] = []
        px = base_scale
        for i in range(n_1h_bars):
            phase = i % 160
            if phase < 70:
                # Strong persistent uptrend -> trending regime
                px += 0.008 * base_scale
            elif phase < 120:
                # Tight alternating sawtooth -> ranging regime (low ER, low ADX)
                px += (0.012 * base_scale) if (i % 2 == 0) else (-0.012 * base_scale)
            elif phase < 145:
                # Sharp reversal downtrend
                px -= 0.010 * base_scale
            else:
                # Moderate chop
                px += (0.006 * base_scale) if (i % 3 != 0) else (-0.011 * base_scale)
            prices_1h.append(max(5.0, px))

        candles_1h: list[Candle] = []
        funding: list[FundingHistoryPoint] = []
        for i, close in enumerate(prices_1h):
            if gap_at_index is not None and gap_at_index <= i < gap_at_index + 3:
                continue
            open_px = prices_1h[i - 1] if i > 0 else close
            spread = 0.005 * base_scale
            candles_1h.append(
                Candle(
                    timestamp_ms=t0 + i * hour_ms,
                    open=open_px,
                    high=max(open_px, close) + spread,
                    low=min(open_px, close) - spread,
                    close=close,
                    volume=1_000.0 + i,
                )
            )
            funding.append(
                FundingHistoryPoint(
                    symbol=sym,
                    timestamp_ms=t0 + i * hour_ms,
                    funding_rate_hourly=0.00005,
                )
            )

        # 60 historical 4h warmup bars before t0, then 4h bars aggregated from prices_1h
        candles_4h: list[Candle] = []
        for k in range(60, 0, -1):
            w_px = base_scale * 0.7 + (60 - k) * (0.004 * base_scale)
            candles_4h.append(
                Candle(
                    timestamp_ms=t0 - k * 4 * hour_ms,
                    open=w_px,
                    high=w_px + 0.01 * base_scale,
                    low=w_px - 0.01 * base_scale,
                    close=w_px + 0.003 * base_scale,
                    volume=4_000.0,
                )
            )
        for idx in range(0, len(prices_1h) - 3, 4):
            chunk_ts = t0 + idx * hour_ms
            sub_px = prices_1h[idx : idx + 4]
            candles_4h.append(
                Candle(
                    timestamp_ms=chunk_ts,
                    open=sub_px[0],
                    high=max(sub_px) + 0.005 * base_scale,
                    low=min(sub_px) - 0.005 * base_scale,
                    close=sub_px[-1],
                    volume=4_000.0,
                )
            )

        dataset[sym] = {
            "candles": {"1h": candles_1h, "4h": candles_4h},
            "funding": funding,
        }
    return dataset


# ---------------------------------------------------------------------------
# 1. CLI --timeframes & MCP days max 208
# ---------------------------------------------------------------------------


def test_cli_timeframes_parsing_validation_and_passthrough(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.parse_timeframes("1h,4h") == ("1h", "4h")
    assert cli.parse_timeframes(" 1H , 4h , 15m ") == ("1h", "4h", "15m")
    assert cli.build_arg_parser().parse_args(["--backtest"]).timeframes == "15m,1h,4h"

    # New candle intervals are valid alongside the backtest's required hourly bars.
    assert cli.parse_timeframes("5m,1h") == ("5m", "1h")
    assert cli.parse_timeframes("1m,1h,1d") == ("1m", "1h", "1d")
    for invalid in ("", "   ", "1h,,4h", "1h,", ",1h", "2m,1h", "1d", "1h,1h", "1H,1h", "15m,4h", "4h"):
        with pytest.raises(ValueError):
            cli.parse_timeframes(invalid)

    # Invalid CLI --timeframes must exit with code 2 cleanly
    code_bad = cli.main(["--backtest", "--timeframes", "15m,4h"])
    assert code_bad == 2
    assert "must include '1h'" in capsys.readouterr().err

    code_bad_tok = cli.main(["--backtest", "--timeframes", "2m,1h"])
    assert code_bad_tok == 2
    assert "Unsupported timeframe" in capsys.readouterr().err

    # Pass-through spy to fetch_backtest_dataset
    captured: list[dict[str, Any]] = []
    dataset = _build_multi_regime_dataset(symbols=("SOL",), n_1h_bars=120)

    def _spy_fetch(**kwargs: Any) -> dict[str, dict[str, Any]]:
        captured.append(dict(kwargs))
        return dataset

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", _spy_fetch)
    code_ok = cli.main(["--backtest", "--symbols", "SOL", "--days", "10", "--timeframes", "1h,4h", "--json"])
    assert code_ok == 0
    assert len(captured) == 1
    assert captured[0]["timeframes"] == ("1h", "4h")
    payload = json.loads(capsys.readouterr().out, parse_constant=_reject_non_finite)
    assert payload["timeframes"] == ["1h", "4h"]


def test_mcp_server_days_max_208() -> None:
    tools_reply = mcp_server.handle_jsonrpc_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    )
    assert tools_reply is not None
    tools = {t["name"]: t for t in tools_reply["result"]["tools"]}
    days_schema = tools["futures_backtest_walk_forward"]["inputSchema"]["properties"]["days"]
    assert days_schema["maximum"] == 208


# ---------------------------------------------------------------------------
# 2. Sharpe & Sortino Math & Edge Cases
# ---------------------------------------------------------------------------


def test_sharpe_and_sortino_math_and_edge_cases() -> None:
    # < 2 returns -> (None, None)
    assert _compute_sharpe_and_sortino([]) == (None, None)
    assert _compute_sharpe_and_sortino([10_000.0]) == (None, None)
    assert _compute_sharpe_and_sortino([10_000.0, 10_100.0]) == (None, None)

    # Zero or negative previous equity -> (None, None)
    assert _compute_sharpe_and_sortino([10_000.0, 0.0, 100.0]) == (None, None)

    # Flat equity -> (0.0, 0.0)
    assert _compute_sharpe_and_sortino([10_000.0, 10_000.0, 10_000.0, 10_000.0]) == (0.0, 0.0)

    # Monotonically rising varying equity (zero negative returns) -> finite Sharpe, sortino is None
    sh_up, so_up = _compute_sharpe_and_sortino([100.0, 101.0, 103.0, 106.0])
    assert sh_up is not None and math.isfinite(sh_up) and sh_up > 0.0
    assert so_up is None

    # Mixed returns -> exact analytical comparison (ddof=1 Sharpe, total-n downside Sortino, sqrt(8760))
    eq = [100.0, 102.0, 99.96, 102.9588, 100.899624]
    rets = [(eq[i] - eq[i - 1]) / eq[i - 1] for i in range(1, len(eq))]
    n = len(rets)
    mean_r = sum(rets) / n
    std_r = math.sqrt(sum((r - mean_r) ** 2 for r in rets) / (n - 1))
    dd_dev = math.sqrt(sum(min(0.0, r) ** 2 for r in rets) / n)
    exp_sharpe = (mean_r / std_r) * math.sqrt(8760.0)
    exp_sortino = (mean_r / dd_dev) * math.sqrt(8760.0)

    got_sharpe, got_sortino = _compute_sharpe_and_sortino(eq)
    assert got_sharpe is not None and got_sortino is not None
    assert got_sharpe == pytest.approx(exp_sharpe, rel=1e-12)
    assert got_sortino == pytest.approx(exp_sortino, rel=1e-12)


def test_sharpe_sortino_and_split_metrics_overflow_and_degenerate_guards() -> None:
    # Extreme single-step jump must not raise OverflowError; returns finite Sharpe (no negative returns -> sortino None)
    sh_jump, so_jump = _compute_sharpe_and_sortino([1.0, 1e200, 1e200])
    assert sh_jump is not None and math.isfinite(sh_jump)
    assert so_jump is None

    # Extreme jump followed by pullback with representable scaled downside -> both Sharpe and Sortino finite
    sh_jump_neg, so_jump_neg = _compute_sharpe_and_sortino([1.0, 1e100, 0.5e100])
    assert sh_jump_neg is not None and math.isfinite(sh_jump_neg)
    assert so_jump_neg is not None and math.isfinite(so_jump_neg)

    # Step return overflowing float64 -> (None, None)
    assert _compute_sharpe_and_sortino([1e-200, 1e200, 1e200]) == (None, None)

    # NaN / Inf / -Inf elements -> (None, None)
    for bad_series in (
        [float("nan"), 100.0, 101.0],
        [100.0, float("nan"), 101.0],
        [100.0, 101.0, float("inf")],
        [100.0, 101.0, float("-inf")],
    ):
        assert _compute_sharpe_and_sortino(bad_series) == (None, None)

    # prev_eq <= 0 anywhere in preceding steps -> (None, None)
    for non_pos_series in (
        [0.0, 100.0, 105.0],
        [-10.0, 100.0, 105.0],
        [100.0, 0.0, 105.0],
        [100.0, -5.0, 105.0],
    ):
        assert _compute_sharpe_and_sortino(non_pos_series) == (None, None)

    # Constant non-zero return series (+10% each bar) -> zero variance, non-zero mean -> (None, None)
    assert _compute_sharpe_and_sortino([100.0, 110.0, 121.0, 133.1]) == (None, None)

    # _build_split_metrics rejects non-finite net_return_pct and excess_return_vs_bh_pct explicitly
    now = datetime.now(timezone.utc)
    with pytest.raises(ValueError, match="Non-finite split net_return_pct"):
        _build_split_metrics(
            window_name="overall",
            start_utc=now,
            end_utc=now,
            bars_evaluated=3,
            start_equity=1e-200,
            end_equity=1e200,
            equity_series=[1e-200, 1e200, 1e200],
            trades=[],
            buy_and_hold_return_pct=0.0,
        )

    with pytest.raises(ValueError, match="Non-finite split excess_return_vs_bh_pct"):
        _build_split_metrics(
            window_name="overall",
            start_utc=now,
            end_utc=now,
            bars_evaluated=3,
            start_equity=1.0,
            end_equity=1e306,
            equity_series=[1.0, 1e306, 1e306],
            trades=[],
            buy_and_hold_return_pct=-1e308,
        )


# ---------------------------------------------------------------------------
# 3. _StrictBaseModel NaN/Inf Rejection & Safety Flags
# ---------------------------------------------------------------------------


def test_strict_base_model_rejects_nan_and_inf_on_m1_models() -> None:
    now = datetime.now(timezone.utc)
    for bad_val in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            BacktestSplitMetrics(
                window_name="out_of_sample",
                start_utc=now,
                end_utc=now,
                bars_evaluated=10,
                total_trades=0,
                wins=0,
                losses=0,
                sharpe_ratio=bad_val,
            )
        with pytest.raises(ValidationError):
            BacktestSplitMetrics(
                window_name="out_of_sample",
                start_utc=now,
                end_utc=now,
                bars_evaluated=10,
                total_trades=0,
                wins=0,
                losses=0,
                sortino_ratio=bad_val,
            )
        with pytest.raises(ValidationError):
            BacktestBarDecisionRecord(
                bar_ts_ms=0,
                bar_close_utc=now,
                in_sample=True,
                symbol="BTC",
                adx_1h=bad_val,
            )
        with pytest.raises(ValidationError):
            BacktestTradeEntryMeta(
                position_id="P1",
                symbol="BTC",
                side="LONG",
                entry_bar_ts_ms=0,
                entry_bar_close_utc=now,
                entry_in_sample=True,
                entry_score=bad_val,
            )
        with pytest.raises(ValidationError):
            BacktestTelemetry(
                eval_timestamps=[0],
                split_idx=1,
                split_ts_ms=0,
                split_utc=now,
                bar_close_dts=[now],
                bar_equities=[bad_val],
                initial_balance_usd=10_000.0,
                final_equity_usd=10_000.0,
            )
        with pytest.raises(ValidationError):
            BarRegimeSummary(
                bars_evaluated=1,
                bar_regime_counts={"ranging": 1},
                bar_regime_pct={"ranging": bad_val},
            )
        with pytest.raises(ValidationError):
            RegimeTradeBreakdown(
                bucket="ranging",
                total_trades=0,
                wins=0,
                losses=0,
                breakeven=0,
                close_reasons={},
                expectancy_usd=bad_val,
            )

    # Safety/integrity literal locks on ResearchMetadata
    with pytest.raises(ValidationError):
        ResearchMetadata(
            generated_at_utc=now,
            paper_trading_only=False,  # type: ignore[arg-type]
            symbols=["BTC"],
            timeframes=["1h", "4h"],
            requested_days=205,
            train_ratio=0.6,
            initial_balance_usd=10_000.0,
            requested_leverage=3.0,
            slippage_bps=5.0,
            taker_fee_bps=5.0,
            trailing_stop_policy={"regime_filtered": True, "baseline_legacy": False},
        )
    with pytest.raises(ValidationError):
        ResearchMetadata(
            generated_at_utc=now,
            strategy_logic_modified=True,  # type: ignore[arg-type]
            symbols=["BTC"],
            timeframes=["1h", "4h"],
            requested_days=205,
            train_ratio=0.6,
            initial_balance_usd=10_000.0,
            requested_leverage=3.0,
            slippage_bps=5.0,
            taker_fee_bps=5.0,
            trailing_stop_policy={"regime_filtered": True, "baseline_legacy": False},
        )


# ---------------------------------------------------------------------------
# 4. WalkForwardBacktester.run vs run_detailed Bit-Identical Parity
# ---------------------------------------------------------------------------


def test_run_vs_run_detailed_bit_identical_parity() -> None:
    dataset = _build_multi_regime_dataset(symbols=("BTC", "ETH", "SOL"), n_1h_bars=220)
    for profile, trailing in (("baseline_legacy", False), ("regime_filtered", True)):
        bt = WalkForwardBacktester(
            initial_balance_usd=10_000.0,
            slippage_bps=5.0,
            taker_fee_bps=5.0,
            requested_leverage=3.0,
            train_ratio=0.6,
            strategy_profile=profile,  # type: ignore[arg-type]
            enable_trailing_stop=trailing,
        )
        rep_a = bt.run(dataset)
        rep_b, telemetry = bt.run_detailed(dataset)

        assert rep_a.final_equity_usd == rep_b.final_equity_usd
        assert rep_a.overall == rep_b.overall
        assert rep_a.in_sample == rep_b.in_sample
        assert rep_a.out_of_sample == rep_b.out_of_sample
        assert rep_a.per_symbol_buy_and_hold_pct == rep_b.per_symbol_buy_and_hold_pct
        assert len(telemetry.all_trades) == rep_b.overall.total_trades
        assert telemetry.final_equity_usd == rep_b.final_equity_usd
        # Trade signatures excluding UUIDs must match identically
        sig_a = [
            (t.symbol, t.side, t.entry_fill_price, t.exit_fill_price, t.realized_pnl_usd, t.close_reason, t.closed_at_utc)
            for t in rep_a.trades_sample
        ]
        sig_b = [
            (t.symbol, t.side, t.entry_fill_price, t.exit_fill_price, t.realized_pnl_usd, t.close_reason, t.closed_at_utc)
            for t in rep_b.trades_sample
        ]
        assert sig_a == sig_b


# ---------------------------------------------------------------------------
# 5. Regime Breakdown, Block Categorization & Full Trade Reconciliation
# ---------------------------------------------------------------------------


def test_regime_breakdown_and_full_trade_export_reconciliation() -> None:
    dataset = _build_multi_regime_dataset(symbols=("BTC", "ETH", "SOL"), n_1h_bars=320)
    report = evaluate_ranging_walk_forward(
        dataset,
        symbols=("BTC", "ETH", "SOL"),
        requested_days=14,
        timeframes=("1h", "4h"),
        train_ratio=0.6,
        n_folds=4,
        oos_fold_bars=30,
    )

    exp = report.regime_exposure_and_blocks
    # Bar regime percentages sum to ~100% per symbol and overall
    for sym in ("BTC", "ETH", "SOL"):
        sym_exp = exp.per_symbol[sym].overall
        assert sum(sym_exp.bar_regime_counts.values()) == sym_exp.bars_evaluated
        assert sum(sym_exp.bar_regime_pct.values()) == pytest.approx(100.0, abs=0.15)
        assert sym_exp.bar_regime_counts["ranging"] > 0

    # Verify regime_filtered blocks ranging bars and logs block reasons
    reg_sig = exp.portfolio_profiles["regime_filtered"]
    assert reg_sig.in_ranging_bars_evaluated > 0
    assert reg_sig.in_ranging_approved_entries == 0
    assert reg_sig.in_ranging_regime_filter_blocked > 0
    assert len(reg_sig.in_ranging_analyst_block_reasons) > 0

    # Verify full untruncated trade export and exact reconciliation
    for profile in ("baseline_legacy", "regime_filtered"):
        rep_overall = report.primary_walk_forward_60_40.profiles[profile].overall
        full_trades = report.trades[profile]
        assert len(full_trades) == rep_overall.total_trades

        overall_buckets = report.trade_regime_breakdown[profile]["overall"]
        assert (
            overall_buckets["ranging"].total_trades
            + overall_buckets["non_ranging"].total_trades
            == len(full_trades)
        )
        assert (
            overall_buckets["ranging"].net_pnl_usd
            + overall_buckets["non_ranging"].net_pnl_usd
            == pytest.approx(sum(t.realized_pnl_usd for t in full_trades), abs=1e-9)
        )

        # Per-symbol reconciliation
        sym_attr = report.per_symbol_attribution[profile]["overall"]
        assert sum(sym_attr[s].total_trades for s in ("BTC", "ETH", "SOL")) == len(full_trades)
        assert sum(sym_attr[s].net_pnl_usd for s in ("BTC", "ETH", "SOL")) == pytest.approx(
            sum(t.realized_pnl_usd for t in full_trades), abs=1e-9
        )


# ---------------------------------------------------------------------------
# 6. Multi-Fold Anchored & Rolling WF Slicing + Zero Lookahead
# ---------------------------------------------------------------------------


def test_multi_fold_walk_forward_slicing_and_zero_lookahead() -> None:
    dataset = _build_multi_regime_dataset(symbols=("BTC", "ETH", "SOL"), n_1h_bars=240)
    report = evaluate_ranging_walk_forward(
        dataset,
        symbols=("BTC", "ETH", "SOL"),
        requested_days=10,
        timeframes=("1h", "4h"),
        n_folds=4,
        oos_fold_bars=25,
    )

    for suite in (
        report.multi_fold_walk_forward.anchored_expanding,
        report.multi_fold_walk_forward.rolling_window,
    ):
        assert len(suite.folds) == 4
        for idx, fold in enumerate(suite.folds):
            assert fold.is_end_utc <= fold.oos_start_utc
            if idx > 0:
                prev = suite.folds[idx - 1]
                assert prev.oos_end_utc <= fold.oos_start_utc

    # Zero-lookahead slicing check: mutate future candles/funding strictly after cutoff_ts
    eval_ts = [c.timestamp_ms for c in dataset["BTC"]["candles"]["1h"][55:]]
    windows = build_multi_fold_windows(eval_ts, n_folds=4, oos_fold_bars=25)
    w_start, w_is, w_oos = windows["anchored_expanding"][0]
    start_ts = eval_ts[w_start]
    end_ts = eval_ts[w_start + w_is + w_oos - 1]

    sliced_clean = slice_dataset_for_window(dataset, symbols=("BTC", "ETH", "SOL"), start_ts=start_ts, end_ts=end_ts)

    mutated = copy.deepcopy(dataset)
    for sym in ("BTC", "ETH", "SOL"):
        for c in mutated[sym]["candles"]["1h"]:
            if c.timestamp_ms > end_ts:
                c.close *= 10.0
                c.high *= 10.0
                c.low *= 0.1
        for c in mutated[sym]["candles"]["4h"]:
            if c.timestamp_ms + 4 * 3_600_000 > end_ts + 3_600_000:
                c.close *= 10.0
                c.high *= 10.0
        for f in mutated[sym]["funding"]:
            if f.timestamp_ms > end_ts:
                f.funding_rate_hourly = 0.05

    sliced_mutated = slice_dataset_for_window(mutated, symbols=("BTC", "ETH", "SOL"), start_ts=start_ts, end_ts=end_ts)
    assert sliced_clean == sliced_mutated

    # Backtester on sliced_clean vs full dataset mutated strictly after end_ts?
    # Note: WalkForwardBacktester on full mutated dataset evaluates more bars, whereas
    # `sliced_mutated` vs `sliced_clean` proves zero future data ever enters the fold window.
    rep_clean = WalkForwardBacktester(train_ratio=(w_is + 0.5) / (w_is + w_oos)).run(sliced_clean)
    rep_mut = WalkForwardBacktester(train_ratio=(w_is + 0.5) / (w_is + w_oos)).run(sliced_mutated)
    assert rep_clean.overall == rep_mut.overall


# ---------------------------------------------------------------------------
# 7. Gap Provenance & Strict JSON / Honest Indonesian Report Serialization
# ---------------------------------------------------------------------------


def test_provenance_gaps_and_report_serialization_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = _build_multi_regime_dataset(
        symbols=("BTC", "ETH", "SOL"),
        n_1h_bars=220,
        gap_at_index=100,  # 3 missing hours -> 1 gap event, 3 missing hours
    )
    monkeypatch.setattr(
        "custom.research.walk_forward_ranging.fetch_backtest_dataset",
        lambda **kwargs: dataset,
    )

    out_json = tmp_path / "wf_ranging.json"
    out_md = tmp_path / "wf_ranging.md"
    report = run_and_save_ranging_research(
        symbols=("BTC", "ETH", "SOL"),
        days=10,
        train_ratio=0.6,
        out_json=out_json,
        out_md=out_md,
    )

    assert isinstance(report, RangingResearchReport)
    assert report.dataset_provenance.zero_fabricated_candles is True
    assert report.dataset_provenance.meets_180d_requirement is False
    for sym in ("BTC", "ETH", "SOL"):
        cov = report.dataset_provenance.per_symbol[sym]
        assert cov.candles_1h_missing_hour_gaps == 1
        assert cov.candles_1h_missing_hours_total == 3

    parsed = json.loads(out_json.read_text(encoding="utf-8"), parse_constant=_reject_non_finite)
    assert parsed["metadata"]["paper_trading_only"] is True
    assert parsed["metadata"]["live_execution_hard_disabled"] is True
    assert parsed["metadata"]["strategy_logic_modified"] is False
    assert parsed["metadata"]["oos_parameter_tuning_performed"] is False

    md_text = out_md.read_text(encoding="utf-8")
    for required_fragment in (
        "Ringkasan Eksekutif & Putusan Jujur",
        "In-Sample",
        "Out-of-Sample",
        "ranging",
        "Buy & Hold",
        "Sharpe",
        "Sortino",
        "Anchored Expanding Folds",
        "Rolling Window Folds",
        "L2 orderbook",
        "whale",
    ):
        assert required_fragment in md_text
    # Ensure report also renders cleanly directly
    assert render_indonesian_report_markdown(report) == md_text
