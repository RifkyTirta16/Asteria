"""Tier 2 E2E Boundary & Corner Case Tests (R1, R2, R3 — 20 tests total)."""

from __future__ import annotations

import json
import math
import os
import signal
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from custom.cli import main
from custom.data.hyperliquid import HyperliquidAPIError
from custom.data.schemas import (
    Candle,
    FundingHistoryPoint,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    TickPriceWindow,
    WhaleDeltaEvent,
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.data.whales import compute_whale_deltas
from custom.engine.ai_desk import AITradingDesk
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import CopilotManager
from custom.engine.models import (
    BacktestReport,
    FundingPayment,
    PaperPosition,
    RiskConfig,
    TradeProposal,
)
from custom.engine.paper_trader import PaperTrader
from custom.engine.risk_gate import RiskGate
from custom.integration.finagent_bridge import dispatch_finagent_payload
from custom.integration.mcp_server import handle_jsonrpc_message
from custom.tests.e2e.conftest import (
    assert_process_group_gone,
    call_with_supported_kwargs,
    find_lingering_processes,
    get_attr_or_key,
    make_candles_from_closes,
    make_closed_trade,
    make_synthetic_dataset,
    make_synthetic_snapshot,
    make_valid_proposal,
    strict_json_loads,
    terminate_process_tree,
)


# ===========================================================================
# R1: Boundary & Corner Cases (7 tests)
# ===========================================================================


@pytest.mark.parametrize("bad_tf", ["", "5m", "1d", "1h,invalid", "1h,2h"])
def test_r1_t2_invalid_timeframes_rejected_with_exit_code_2(
    bad_tf: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _should_not_fetch(**kwargs: Any) -> dict[str, Any]:
        raise AssertionError(f"fetch_backtest_dataset should not be called for invalid --timeframes={bad_tf!r}")

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", _should_not_fetch)
    rc = main(["--backtest", "--symbols", "BTC", "--timeframes", bad_tf, "--days", "7"])
    assert rc == 2
    err = capsys.readouterr().err
    assert err.strip() != ""


def test_r1_t2_days_and_train_ratio_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for bad_args in (
        ["--backtest", "--days", "0"],
        ["--backtest", "--days", "-5"],
        ["--backtest", "--train-ratio", "0.09"],
        ["--backtest", "--train-ratio", "0.91"],
        ["--backtest", "--train-ratio", "nan"],
        ["--backtest", "--train-ratio", "inf"],
    ):
        rc = main(bad_args)
        assert rc == 2, f"Expected exit code 2 for {bad_args}, got {rc}"
        assert capsys.readouterr().err.strip() != ""

    dataset = make_synthetic_dataset(symbols=("BTC",), n_1h_bars=160, regime_pattern="mixed")
    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", lambda **kwargs: dataset)

    for ok_ratio in ("0.1", "0.9"):
        rc = main(["--backtest", "--symbols", "BTC", "--days", "7", "--train-ratio", ok_ratio, "--json"])
        assert rc == 0
        payload = strict_json_loads(capsys.readouterr().out)
        report = BacktestReport.model_validate(payload["report"])
        assert report.in_sample.bars_evaluated >= 1
        assert report.out_of_sample.bars_evaluated >= 1


def test_r1_t2_minimum_bars_warmup_boundary() -> None:
    bt = WalkForwardBacktester(warmup_bars=55)

    ds_55 = make_synthetic_dataset(symbols=("BTC",), n_1h_bars=55, regime_pattern="mixed")
    with pytest.raises(ValueError, match="Insufficient 1h candles"):
        bt.run(ds_55, symbols=("BTC",))

    ds_58 = make_synthetic_dataset(symbols=("BTC",), n_1h_bars=58, regime_pattern="mixed")
    with pytest.raises(ValueError, match="Insufficient evaluation bars"):
        bt.run(ds_58, symbols=("BTC",))

    ds_59 = make_synthetic_dataset(symbols=("BTC",), n_1h_bars=59, regime_pattern="mixed")
    report = bt.run(ds_59, symbols=("BTC",))
    assert report.in_sample.bars_evaluated + report.out_of_sample.bars_evaluated == 4


def test_r1_t2_zero_std_flat_price_zero_trades_sharpe_sortino_safe(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    flat_ds = make_synthetic_dataset(
        symbols=("BTC",),
        n_1h_bars=120,
        regime_pattern="flat",
        include_15m=False,
    )
    bt = WalkForwardBacktester(strategy_profile="regime_filtered")
    report = bt.run(flat_ds, symbols=("BTC",))
    assert report.overall.total_trades == 0
    for split in (report.overall, report.in_sample, report.out_of_sample):
        assert split.sharpe_ratio is None or (math.isfinite(split.sharpe_ratio) and split.sharpe_ratio == 0.0)
        assert split.sortino_ratio is None or (math.isfinite(split.sortino_ratio) and split.sortino_ratio == 0.0)
    assert any("LOW_SAMPLE_SIZE" in w for w in report.overall.warnings)
    strict_json_loads(report.model_dump_json())

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", lambda **kwargs: flat_ds)
    rc = main(["--backtest", "--symbols", "BTC", "--timeframes", "1h,4h", "--days", "5", "--json"])
    assert rc == 0
    strict_json_loads(capsys.readouterr().out)


def test_r1_t2_15m_contamination_vs_1h_4h_isolation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    start_ts = 1_700_000_000_000
    h1_ms = 3_600_000
    h4_ms = 4 * h1_ms
    m15_ms = 900_000
    n_1h = 200
    warmup_4h = 60

    # 4h flat/neutral (0.0); 1h steadily bullish (+1.5); 15m bullish ONLY in tail 60 bars (+0.75)
    c_4h = make_candles_from_closes(
        [100.0 for _ in range(warmup_4h + n_1h // 4 + 2)],
        interval_ms=h4_ms,
        wick=0.2,
        start_ts=start_ts - warmup_4h * h4_ms,
    )
    c_1h = make_candles_from_closes(
        [100.0 + i * 0.5 for i in range(n_1h)],
        interval_ms=h1_ms,
        wick=0.3,
        start_ts=start_ts,
    )
    tail_start_ts = start_ts + (n_1h - 60) * h1_ms
    c_15m = make_candles_from_closes(
        [170.0 + j * 0.25 for j in range(60 * 4)],
        interval_ms=m15_ms,
        wick=0.1,
        start_ts=tail_start_ts,
    )
    funding = [
        FundingHistoryPoint(
            symbol="BTC",
            timestamp_ms=start_ts + i * h1_ms,
            funding_rate_hourly=0.00001,
            premium=0.0,
        )
        for i in range(n_1h)
    ]

    def _dataset_for_timeframes(*, timeframes: tuple[str, ...] = ("15m", "1h", "4h"), **kwargs: Any) -> dict[str, Any]:
        candles: dict[str, Any] = {"1h": c_1h, "4h": c_4h}
        if "15m" in timeframes:
            candles["15m"] = c_15m
        return {"BTC": {"candles": candles, "funding": funding}}

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", _dataset_for_timeframes)

    rc_contaminated = main(
        [
            "--backtest",
            "--symbols",
            "BTC",
            "--strategy",
            "baseline_legacy",
            "--timeframes",
            "15m,1h,4h",
            "--days",
            "9",
            "--json",
        ]
    )
    assert rc_contaminated == 0
    contaminated = BacktestReport.model_validate(strict_json_loads(capsys.readouterr().out)["report"])
    assert contaminated.in_sample.total_trades == 0
    assert contaminated.out_of_sample.total_trades > 0

    rc_isolated = main(
        [
            "--backtest",
            "--symbols",
            "BTC",
            "--strategy",
            "baseline_legacy",
            "--timeframes",
            "1h,4h",
            "--days",
            "9",
            "--json",
        ]
    )
    assert rc_isolated == 0
    isolated = BacktestReport.model_validate(strict_json_loads(capsys.readouterr().out)["report"])
    assert isolated.in_sample.total_trades == 0
    assert isolated.out_of_sample.total_trades == 0


def test_r1_t2_pure_ranging_regime_filter_blocks_where_baseline_may_trade() -> None:
    ds = make_synthetic_dataset(
        symbols=("SOL",),
        n_1h_bars=120,
        regime_pattern="ranging",
        include_15m=False,
    )
    baseline_rep = WalkForwardBacktester(strategy_profile="baseline_legacy").run(ds, symbols=("SOL",))
    regime_rep = WalkForwardBacktester(strategy_profile="regime_filtered").run(ds, symbols=("SOL",))

    assert baseline_rep.overall.total_trades > 0
    assert regime_rep.overall.total_trades < baseline_rep.overall.total_trades


def test_r1_t2_missing_symbol_and_api_error_exit_code_1(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ds_btc = make_synthetic_dataset(symbols=("BTC",), n_1h_bars=100)
    with pytest.raises(KeyError, match="ETH"):
        WalkForwardBacktester().run(ds_btc, symbols=("ETH",))

    def _raise_api(**kwargs: Any) -> dict[str, Any]:
        raise HyperliquidAPIError("HTTP 503 upstream unavailable", status_code=503)

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", _raise_api)
    rc = main(["--backtest", "--symbols", "BTC", "--json"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "\x1b[" not in out
    err_payload = strict_json_loads(out)
    assert "503" in err_payload["error"]


# ===========================================================================
# R2: Boundary & Corner Cases (7 tests)
# ===========================================================================


@pytest.mark.parametrize("bad_cycles", ["0", "-2"])
def test_r2_t2_cli_max_cycles_zero_and_negative_rejected(
    bad_cycles: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    snap_db = tmp_path / "should_not_exist.db"
    rc = main(["--watch", "1", "--max-cycles", bad_cycles, "--snapshot-db", str(snap_db)])
    assert rc == 2
    err = capsys.readouterr().err
    assert "--max-cycles" in err
    assert not snap_db.exists()


@pytest.mark.parametrize("bad_secs", ["-5", "0", "nan", "inf"])
def test_r2_t2_cli_negative_and_nonfinite_max_seconds_rejected(
    bad_secs: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Existing validation checks
    assert main(["--watch", "0.5"]) == 2
    assert main(["--ws-seconds", "0"]) == 2
    _ = capsys.readouterr()

    snap_db = tmp_path / "should_not_exist_secs.db"
    rc = main(["--watch", "1", "--max-seconds", bad_secs, "--snapshot-db", str(snap_db)])
    assert rc == 2
    err = capsys.readouterr().err
    assert err.strip() != ""
    assert not snap_db.exists()


def test_r2_t2_nan_inf_payload_rejected_allow_inf_nan_false() -> None:
    from custom.data.schemas import L2BookSnapshotRecord

    for bad_val in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            OrderbookSummary(
                best_bid=100.0,
                best_ask=101.0,
                mid_price=100.5,
                spread_bps=bad_val,
                bid_notional_top_n=1000.0,
                ask_notional_top_n=1000.0,
                imbalance_ratio=0.0,
                levels=5,
            )
        with pytest.raises(ValidationError):
            WhalePosition(
                wallet="0x1111111111111111111111111111111111111111",
                label="w1",
                symbol="BTC",
                side="LONG",
                size_coins=1.0,
                notional_usd=100.0,
                entry_price=100.0,
                unrealized_pnl_usd=bad_val,
            )
        with pytest.raises(ValidationError):
            WhaleWalletSnapshot(
                wallet="0x1111111111111111111111111111111111111111",
                label="w1",
                account_value_usd=bad_val,
                total_notional_usd=0.0,
                withdrawable_usd=0.0,
            )
        with pytest.raises(ValidationError):
            WhaleDeltaEvent(
                wallet="0x1111111111111111111111111111111111111111",
                label="w1",
                wallet_type="directional_whale",
                symbol="BTC",
                event_type="INCREASED",
                side="LONG",
                prev_notional_usd=100.0,
                curr_notional_usd=200.0,
                delta_notional_usd=bad_val,
                observed_at_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
            )
        with pytest.raises(ValidationError):
            TickPriceWindow(
                symbol="BTC",
                last_price=bad_val,
                window_low=100.0,
                window_high=101.0,
                tick_count=1,
                last_update_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
            )
        assert L2BookSnapshotRecord.model_config.get("allow_inf_nan") is False
        with pytest.raises(ValidationError):
            L2BookSnapshotRecord(
                symbol="BTC",
                observed_at_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
                timestamp_ms=1_780_315_200_000,
                exchange_time_ms=None,
                source="ws_l2Book",
                orderbook={
                    "best_bid": 100.0,
                    "best_ask": 101.0,
                    "mid_price": 100.5,
                    "spread_bps": bad_val,
                    "bid_notional_top_n": 1000.0,
                    "ask_notional_top_n": 1000.0,
                    "imbalance_ratio": 0.0,
                    "levels": 5,
                },
            )


def test_r2_t2_whale_fetch_error_persisted_honestly(tmp_path: Path) -> None:
    from custom.data.snapshot_store import SnapshotStore

    t1 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 12, 1, 0, tzinfo=timezone.utc)
    w_ok = WhaleWalletSnapshot(
        wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
        label="Healthy Whale",
        wallet_type="directional_whale",
        account_value_usd=1_000_000.0,
        total_notional_usd=200_000.0,
        withdrawable_usd=800_000.0,
        positions=[
            WhalePosition(
                wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
                label="Healthy Whale",
                symbol="BTC",
                side="LONG",
                size_coins=2.0,
                notional_usd=200_000.0,
                entry_price=100_000.0,
                unrealized_pnl_usd=1_000.0,
            )
        ],
    )
    w_prev_2 = WhaleWalletSnapshot(
        wallet="0x53f8f390fd4f70941c5d160a964f6893c8dbceff",
        label="Flaky Whale",
        wallet_type="directional_whale",
        account_value_usd=500_000.0,
        total_notional_usd=100_000.0,
        withdrawable_usd=400_000.0,
        positions=[
            WhalePosition(
                wallet="0x53f8f390fd4f70941c5d160a964f6893c8dbceff",
                label="Flaky Whale",
                symbol="BTC",
                side="LONG",
                size_coins=1.0,
                notional_usd=100_000.0,
                entry_price=100_000.0,
                unrealized_pnl_usd=500.0,
            )
        ],
    )
    w_err = WhaleWalletSnapshot(
        wallet="0x53f8f390fd4f70941c5d160a964f6893c8dbceff",
        label="Flaky Whale",
        wallet_type="directional_whale",
        account_value_usd=0.0,
        total_notional_usd=0.0,
        withdrawable_usd=0.0,
        positions=[],
        fetch_error="HTTP 503",
    )

    deltas = compute_whale_deltas([w_ok, w_prev_2], [w_ok, w_err], observed_at_utc=t2)
    assert deltas == []

    snap = make_synthetic_snapshot("BTC", whales=[w_ok, w_err], collected_at_utc=t2)
    snap.whale_deltas = deltas

    with SnapshotStore(tmp_path / "err_whale.db") as store:
        store.record_cycle(snap)
        queried = call_with_supported_kwargs(
            store.query_whale_snapshots_at, as_of_ms=int(t2.timestamp() * 1000)
        )
        errors = [get_attr_or_key(w, "fetch_error") for w in queried]
        assert "HTTP 503" in errors


def test_r2_t2_cli_watch_ws_sigterm_clean_shutdown(
    tmp_path: Path,
    mock_hyperliquid_server: Any,
) -> None:
    from custom.data.snapshot_store import SnapshotStore

    snap_db = tmp_path / "sigterm_snap.db"
    paper_db = tmp_path / "sigterm_paper.db"
    proc = mock_hyperliquid_server.popen_cli(
        [
            "--symbols",
            "BTC",
            "--mode",
            "deterministic",
            "--watch",
            "10",
            "--ws",
            "--max-cycles",
            "20",
            "--snapshot-db",
            str(snap_db),
            "--db",
            str(paper_db),
        ]
    )
    pgid = os.getpgid(proc.pid)

    deadline = time.monotonic() + 12.0
    cycle_recorded = False
    while time.monotonic() < deadline:
        if snap_db.exists():
            try:
                with SnapshotStore(snap_db) as store:
                    counts = store.get_counts()
                    counts_dict = counts.model_dump() if hasattr(counts, "model_dump") else dict(counts)
                    if sum(v for k, v in counts_dict.items() if "cycle" in k.lower()) >= 1:
                        cycle_recorded = True
                        break
            except sqlite3.OperationalError:
                time.sleep(0.15)
                continue
        time.sleep(0.15)

    assert cycle_recorded, "Cycle 1 was not persisted before SIGTERM deadline"

    rc = terminate_process_tree(proc, sig=signal.SIGTERM, timeout=5.0)
    assert rc == 0, f"Expected clean SIGTERM exit 0, got {rc}"
    assert_process_group_gone(pgid)
    assert find_lingering_processes(str(snap_db)) == []

    conn = sqlite3.connect(str(snap_db))
    try:
        assert conn.execute("PRAGMA integrity_check;").fetchall() == [("ok",)]
    finally:
        conn.close()


def test_r2_t2_cli_watch_ws_empty_ws_fallback(
    tmp_path: Path,
    mock_hyperliquid_server: Any,
) -> None:
    from custom.data.snapshot_store import SnapshotStore

    mock_hyperliquid_server.state.ws_mode = "empty"
    snap_db = tmp_path / "empty_ws_snap.db"
    paper_db = tmp_path / "empty_ws_paper.db"
    res = mock_hyperliquid_server.run_cli(
        [
            "--symbols",
            "BTC,ETH",
            "--mode",
            "deterministic",
            "--watch",
            "1",
            "--ws",
            "--max-cycles",
            "1",
            "--snapshot-db",
            str(snap_db),
            "--db",
            str(paper_db),
        ],
        timeout=15.0,
    )
    assert res.returncode == 0, f"stderr: {res.stderr}"

    with SnapshotStore(snap_db) as store:
        counts = store.get_counts()
        counts_dict = counts.model_dump() if hasattr(counts, "model_dump") else dict(counts)
        assert sum(v for k, v in counts_dict.items() if "cycle" in k.lower()) == 1
        assert sum(v for k, v in counts_dict.items() if "window" in k.lower()) == 0
        l2_rows = call_with_supported_kwargs(
            store.query_l2_snapshots,
            symbol="BTC",
            as_of_ms=int(time.time() * 1000) + 60_000,
        )
        assert len(l2_rows) >= 1
        assert any(get_attr_or_key(r, "source") == "rest_l2Book" for r in l2_rows)


def test_r2_t2_query_before_earliest_timestamp_returns_empty(tmp_path: Path) -> None:
    from custom.data.snapshot_store import SnapshotStore

    t1 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    t1_ms = int(t1.timestamp() * 1000)
    w1 = WhaleWalletSnapshot(
        wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
        label="Systemic L/S",
        wallet_type="directional_whale",
        account_value_usd=2_000_000.0,
        total_notional_usd=500_000.0,
        withdrawable_usd=1_500_000.0,
        positions=[
            WhalePosition(
                wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
                label="Systemic L/S",
                symbol="BTC",
                side="LONG",
                size_coins=5.0,
                notional_usd=500_000.0,
                entry_price=100_000.0,
                unrealized_pnl_usd=1_000.0,
            )
        ],
    )
    snap = make_synthetic_snapshot("BTC", whales=[w1], collected_at_utc=t1)

    with SnapshotStore(tmp_path / "before_earliest.db") as store:
        store.record_cycle(snap)
        l2_before = call_with_supported_kwargs(store.query_l2_snapshots, symbol="BTC", as_of_ms=t1_ms - 1)
        whales_before = call_with_supported_kwargs(store.query_whale_snapshots_at, as_of_ms=t1_ms - 1)
        assert list(l2_before) == []
        assert list(whales_before) == []


# ===========================================================================
# R3: Boundary & Corner Cases (6 tests)
# ===========================================================================


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf")])
def test_r3_strict_models_reject_nan_and_inf_inputs(bad_val: float) -> None:
    with pytest.raises(ValidationError):
        Candle(timestamp_ms=1_700_000_000_000, open=100.0, high=101.0, low=99.0, close=bad_val, volume=10.0)
    with pytest.raises(ValidationError):
        OrderbookSummary(
            best_bid=100.0,
            best_ask=101.0,
            mid_price=100.5,
            spread_bps=bad_val,
            bid_notional_top_n=100.0,
            ask_notional_top_n=100.0,
            imbalance_ratio=0.0,
            levels=5,
        )
    with pytest.raises(ValidationError):
        WhalePosition(
            wallet="0x1111111111111111111111111111111111111111",
            label="w",
            symbol="BTC",
            side="LONG",
            size_coins=1.0,
            notional_usd=100.0,
            entry_price=100.0,
            unrealized_pnl_usd=bad_val,
        )
    with pytest.raises(ValidationError):
        TradeProposal(symbol="BTC", side="LONG", entry_price=bad_val, stop_loss=95.0, take_profit=110.0)
    with pytest.raises(ValidationError):
        RiskConfig(max_leverage=bad_val)
    with pytest.raises(ValidationError):
        PaperPosition(
            position_id="P1",
            symbol="BTC",
            side="LONG",
            size_coins=1.0,
            entry_price=100.0,
            entry_fill_price=100.0,
            mark_price=bad_val,
            stop_loss=95.0,
            take_profit=110.0,
            liquidation_price=67.0,
            leverage=3.0,
            notional_usd=100.0,
            margin_locked_usd=33.33,
            entry_fee_usd=0.05,
            opened_at_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
            updated_at_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
        )
    with pytest.raises(ValidationError):
        FundingPayment(
            position_id="P1",
            symbol="BTC",
            side="LONG",
            funding_hour_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
            funding_rate_hourly=bad_val,
            notional_usd=100.0,
            payment_usd=0.0,
        )
    with pytest.raises(ValueError):
        strict_json_loads(json.dumps({"x": bad_val}, allow_nan=True))


def test_r3_risk_gate_boundary_values_dd_leverage_rr_liq_cooldown() -> None:
    gate = RiskGate(RiskConfig())
    fixed_now = datetime(2026, 6, 1, 16, 0, 0, tzinfo=timezone.utc)

    # 1. Daily drawdown kill-switch: 4.9% pass vs 5.0% block
    prop = make_valid_proposal("BTC", "LONG")
    d_dd_ok = gate.evaluate(prop, 9_510.0, 10_000.0, [], eval_time_utc=fixed_now)
    assert d_dd_ok.approved is True and d_dd_ok.kill_switch_triggered is False
    d_dd_hit = gate.evaluate(prop, 9_500.0, 10_000.0, [], eval_time_utc=fixed_now)
    assert d_dd_hit.approved is False and d_dd_hit.kill_switch_triggered is True

    # 2. Max leverage hard cap & requested leverage bounds
    assert RiskConfig(max_leverage=10.0).max_leverage == 10.0
    with pytest.raises(ValidationError):
        RiskConfig(max_leverage=10.0001)
    assert gate.evaluate(make_valid_proposal("BTC", "LONG", requested_leverage=5.0), 10_000.0, 10_000.0, []).approved is True
    assert gate.evaluate(make_valid_proposal("BTC", "LONG", requested_leverage=5.01), 10_000.0, 10_000.0, []).approved is False
    assert gate.evaluate(make_valid_proposal("BTC", "LONG", requested_leverage=0.99), 10_000.0, 10_000.0, []).approved is False

    # 3. Min R:R ratio: 1.99 rejected, 2.00 approved, RiskConfig < 2.0 rejected
    with pytest.raises(ValidationError):
        RiskConfig(min_rr_ratio=1.99)
    assert gate.evaluate(make_valid_proposal("BTC", "LONG", take_profit=109.95), 10_000.0, 10_000.0, []).approved is False
    assert gate.evaluate(make_valid_proposal("BTC", "LONG", take_profit=110.0), 10_000.0, 10_000.0, []).approved is True

    # 4. Liquidation buffer: 24.9% rejected vs 25.1% approved (5x LONG entry=100 -> liq=80.5 -> dist=19.5)
    d_liq_low = gate.evaluate(
        make_valid_proposal("BTC", "LONG", requested_leverage=5.0, stop_loss=85.3555, take_profit=135.0),
        10_000.0,
        10_000.0,
        [],
    )
    assert d_liq_low.approved is False
    d_liq_ok = gate.evaluate(
        make_valid_proposal("BTC", "LONG", requested_leverage=5.0, stop_loss=85.3945, take_profit=135.0),
        10_000.0,
        10_000.0,
        [],
    )
    assert d_liq_ok.approved is True

    # 5. Post-stop cooldown: 359m rejected vs 360m approved
    closed = make_closed_trade("BTC", "LONG", pnl=-100.0, reason="STOP_LOSS", closed_at=fixed_now)
    d_cd_359 = gate.evaluate(
        prop, 10_000.0, 10_000.0, [], recent_closed_trades=[closed], eval_time_utc=fixed_now + timedelta(minutes=359)
    )
    assert d_cd_359.approved is False
    d_cd_360 = gate.evaluate(
        prop, 10_000.0, 10_000.0, [], recent_closed_trades=[closed], eval_time_utc=fixed_now + timedelta(minutes=360)
    )
    assert d_cd_360.approved is True


def test_r3_risk_gate_non_finite_and_invalid_inputs_handled_deterministically() -> None:
    gate = RiskGate(RiskConfig())
    valid_prop = make_valid_proposal("BTC", "LONG")

    for bad_eq in (0.0, -100.0, float("nan")):
        dec = gate.evaluate(valid_prop, bad_eq, 10_000.0, [])
        assert dec.approved is False
        assert len(dec.rejection_reasons) >= 1

    dec_inf_funding = gate.evaluate(valid_prop, 10_000.0, 10_000.0, [], current_funding_hourly=float("inf"))
    assert dec_inf_funding.approved is False
    assert len(dec_inf_funding.rejection_reasons) >= 1

    dec_no_sl = gate.evaluate(make_valid_proposal("BTC", "LONG", stop_loss=None), 10_000.0, 10_000.0, [])
    assert dec_no_sl.approved is False
    assert len(dec_no_sl.rejection_reasons) >= 1


def test_r3_secret_redaction_in_ai_desk_and_finagent_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "SECRET_GEMINI_TOKEN_999")
    monkeypatch.setenv("OPENAI_API_KEY", "SECRET_OPENAI_TOKEN_888")

    def _403_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"error": "denied for SECRET_GEMINI_TOKEN_999 and SECRET_OPENAI_TOKEN_888"},
        )

    snap = make_synthetic_snapshot("BTC", direction="bullish", regime="trending")
    with httpx.Client(transport=httpx.MockTransport(_403_handler)) as client:
        desk = AITradingDesk(mode="gemini", allow_fallback=True, http_client=client)
        result = desk.analyze_symbol(snap, "BTC")

    dumped = result.model_dump_json()
    assert "SECRET_GEMINI_TOKEN_999" not in dumped
    assert "SECRET_OPENAI_TOKEN_888" not in dumped
    assert result.analysis_mode == "deterministic_fallback"

    bridge_res = dispatch_finagent_payload(
        {
            "action": "run",
            "api_keys": {"TEST_KEY_R3": "TOP_SECRET_ABC"},
            "params": {"strategy_profile": "invalid_profile_TOP_SECRET_ABC", "snapshot": snap.to_json_dict()},
        }
    )
    assert bridge_res["success"] is False
    assert "TOP_SECRET_ABC" not in json.dumps(bridge_res)
    assert "TEST_KEY_R3" not in os.environ


def test_r3_non_paper_execution_target_blocked_across_all_surfaces() -> None:
    snap = make_synthetic_snapshot("BTC", direction="bullish", regime="trending", imbalance_ratio=0.35)
    desk = AITradingDesk(mode="deterministic", strategy_profile="regime_filtered")
    gate = RiskGate(RiskConfig())

    with PaperTrader(":memory:") as trader:
        copilot = CopilotManager(paper_trader=trader, risk_gate=gate, desk=desk)
        ticket = copilot.prepare_ticket(snap, "BTC", requested_leverage=3.0)
        assert ticket.status == "PENDING_CONFIRMATION"

        for bad_target in ("live", "mainnet", "hyperliquid", "", "LIVE"):
            with pytest.raises(PermissionError, match="LIVE_EXECUTION_BLOCKED"):
                copilot.confirm_ticket(
                    ticket_id=ticket.ticket_id,
                    confirm_token=ticket.confirm_token,
                    current_mark_price=snap.markets["BTC"].mark_price,
                    execution_target=bad_target,
                )

    mcp_resp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "futures_copilot_ticket",
                "arguments": {
                    "operation": "confirm",
                    "ticket_id": ticket.ticket_id,
                    "confirm_token": ticket.confirm_token,
                    "execution_target": "live",
                    "db_path": ":memory:",
                },
            },
        }
    )
    assert mcp_resp is not None
    assert mcp_resp["result"]["isError"] is True
    assert "LIVE_EXECUTION_BLOCKED" in mcp_resp["result"]["content"][0]["text"]


def test_r3_deterministic_mode_works_offline_with_zero_api_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in ("LLM_PROVIDER", "GEMINI_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    snap = make_synthetic_snapshot("BTC", direction="bullish", regime="trending")
    desk = AITradingDesk(mode="auto", allow_fallback=True)
    result = desk.analyze_symbol(snap, "BTC")
    assert result.analysis_mode == "deterministic_fallback"
    assert result.provider_used == "deterministic"
    assert len(result.notes) >= 1
