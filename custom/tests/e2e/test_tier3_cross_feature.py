"""Tier 3 E2E Cross-Feature Combination Tests (R1, R2, R3 — 6 tests total)."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from custom.cli import main
from custom.data.schemas import (
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.data.whales import compute_whale_deltas
from custom.data.ws_feed import HyperliquidWebSocketFeed
from custom.engine.ai_desk import AITradingDesk
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import CopilotManager, evaluate_graduation_gate
from custom.engine.models import BacktestReport, RiskConfig
from custom.engine.paper_trader import PaperTrader
from custom.engine.risk_gate import RiskGate
from custom.tests.e2e.conftest import (
    call_with_supported_kwargs,
    get_attr_or_key,
    make_synthetic_dataset,
    make_synthetic_snapshot,
    make_valid_proposal,
    strict_json_loads,
)


# ===========================================================================
# R1: Cross-Feature Combinations (3 tests)
# ===========================================================================


def test_r1_t3_compare_1h_4h_json_parity_and_vs_single_runs(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dataset = make_synthetic_dataset(
        symbols=("BTC", "SOL"),
        n_1h_bars=220,
        regime_pattern="mixed",
        include_15m=False,
    )
    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", lambda **kwargs: dataset)

    assert main(["--backtest", "--symbols", "BTC,SOL", "--timeframes", "1h,4h", "--strategy", "compare", "--days", "30", "--json"]) == 0
    cmp_payload = strict_json_loads(capsys.readouterr().out)
    assert cmp_payload["mode"] == "walk_forward_backtest_compare"
    cmp_base = BacktestReport.model_validate(cmp_payload["baseline_legacy"])
    cmp_reg = BacktestReport.model_validate(cmp_payload["regime_filtered"])

    assert main(["--backtest", "--symbols", "BTC,SOL", "--timeframes", "1h,4h", "--strategy", "baseline_legacy", "--days", "30", "--json"]) == 0
    single_base = BacktestReport.model_validate(strict_json_loads(capsys.readouterr().out)["report"])

    assert main(["--backtest", "--symbols", "BTC,SOL", "--timeframes", "1h,4h", "--strategy", "regime_filtered", "--days", "30", "--json"]) == 0
    single_reg = BacktestReport.model_validate(strict_json_loads(capsys.readouterr().out)["report"])

    for pair_a, pair_b in ((cmp_base, single_base), (cmp_reg, single_reg)):
        assert pair_a.final_equity_usd == pytest.approx(pair_b.final_equity_usd)
        assert pair_a.overall.total_trades == pair_b.overall.total_trades
        assert pair_a.in_sample.net_return_pct == pytest.approx(pair_b.in_sample.net_return_pct)
        assert pair_a.out_of_sample.net_return_pct == pytest.approx(pair_b.out_of_sample.net_return_pct)
        assert pair_a.overall.sharpe_ratio == pair_b.overall.sharpe_ratio
        assert pair_a.overall.sortino_ratio == pair_b.overall.sortino_ratio
        assert pair_a.per_symbol_buy_and_hold_pct == pair_b.per_symbol_buy_and_hold_pct

    assert cmp_base.per_symbol_buy_and_hold_pct == cmp_reg.per_symbol_buy_and_hold_pct
    assert cmp_base.overall.buy_and_hold_return_pct == cmp_reg.overall.buy_and_hold_return_pct
    assert cmp_base.overall.bars_evaluated == cmp_reg.overall.bars_evaluated


def test_r1_t3_trailing_stop_toggle_and_graduation_check_with_timeframes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dataset = make_synthetic_dataset(
        symbols=("BTC", "ETH"),
        n_1h_bars=200,
        regime_pattern="mixed",
        include_15m=False,
    )
    recorded_calls: list[dict[str, Any]] = []

    def _spy_fetch(**kwargs: Any) -> dict[str, dict[str, Any]]:
        recorded_calls.append(dict(kwargs))
        return dataset

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", _spy_fetch)

    assert main(["--backtest", "--symbols", "BTC,ETH", "--timeframes", "1h,4h", "--no-trailing-stop", "--days", "8", "--json"]) == 0
    rep_off = BacktestReport.model_validate(strict_json_loads(capsys.readouterr().out)["report"])
    assert rep_off.trailing_stop_enabled is False

    assert main(["--backtest", "--symbols", "BTC,ETH", "--timeframes", "1h,4h", "--trailing-stop", "--days", "8", "--json"]) == 0
    rep_on = BacktestReport.model_validate(strict_json_loads(capsys.readouterr().out)["report"])
    assert rep_on.trailing_stop_enabled is True

    grad_db = tmp_path / "grad.db"
    assert main(["--graduation-check", "--symbols", "BTC,ETH", "--timeframes", "1h,4h", "--days", "45", "--db", str(grad_db), "--json"]) == 0
    grad_payload = strict_json_loads(capsys.readouterr().out)
    assert grad_payload["paper_copilot_only"] is True
    assert grad_payload["live_execution_hard_disabled"] is True
    assert grad_payload["graduation_gate"]["live_execution_unlocked"] is False
    assert grad_payload["backtest_report"]["days"] >= 1
    assert recorded_calls[-1]["days"] == 45
    assert tuple(recorded_calls[-1]["timeframes"]) == ("1h", "4h")


def test_r1_t3_zero_lookahead_1h_4h_with_strategy_compare() -> None:
    ds_orig = make_synthetic_dataset(
        symbols=("BTC", "SOL"),
        n_1h_bars=180,
        regime_pattern="mixed",
        include_15m=False,
    )
    t_cut = ds_orig["BTC"]["candles"]["1h"][115].timestamp_ms
    cutoff_dt = datetime.fromtimestamp((t_cut + 3_600_000) / 1000.0, tz=timezone.utc)

    ds_mutated = copy.deepcopy(ds_orig)
    for sym in ("BTC", "SOL"):
        for tf in ("1h", "4h"):
            for candle in ds_mutated[sym]["candles"][tf]:
                if candle.timestamp_ms > t_cut:
                    candle.open *= 4.0
                    candle.high *= 4.5
                    candle.low *= 0.25
                    candle.close *= 4.0
        for f_pt in ds_mutated[sym]["funding"]:
            if f_pt.timestamp_ms > t_cut:
                f_pt.funding_rate_hourly = 0.01

    for profile in ("regime_filtered", "baseline_legacy"):
        rep_a = WalkForwardBacktester(strategy_profile=profile).run(ds_orig, symbols=("BTC", "SOL"))
        rep_b = WalkForwardBacktester(strategy_profile=profile).run(ds_mutated, symbols=("BTC", "SOL"))

        early_a = [
            (t.symbol, t.side, t.entry_fill_price, t.exit_fill_price, t.close_reason, t.realized_pnl_usd, t.total_funding_usd)
            for t in rep_a.trades_sample
            if t.closed_at_utc <= cutoff_dt
        ]
        early_b = [
            (t.symbol, t.side, t.entry_fill_price, t.exit_fill_price, t.close_reason, t.realized_pnl_usd, t.total_funding_usd)
            for t in rep_b.trades_sample
            if t.closed_at_utc <= cutoff_dt
        ]
        assert early_a == early_b


# ===========================================================================
# R2: Cross-Feature Combination (1 test)
# ===========================================================================


def test_r2_t3_simultaneous_l2_whale_delta_and_zero_lookahead_replay(tmp_path: Path) -> None:
    from custom.data.snapshot_store import SnapshotStore

    t1 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 12, 5, 0, tzinfo=timezone.utc)
    t1_ms = int(t1.timestamp() * 1000)
    t2_ms = int(t2.timestamp() * 1000)

    feed = HyperliquidWebSocketFeed(["BTC"])
    feed.process_raw_message(
        {
            "channel": "l2Book",
            "data": {
                "coin": "BTC",
                "time": t1_ms,
                "levels": [
                    [{"px": "60000.0", "sz": "4.0", "n": 1}],
                    [{"px": "60010.0", "sz": "3.0", "n": 1}],
                ],
            },
        },
        now_utc=t1,
    )
    ws_obs_1 = feed.drain_orderbook_snapshots()
    ws_win_1 = list(feed.snapshot_and_reset_windows().values())

    w_dir_1 = WhaleWalletSnapshot(
        wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
        label="Systemic L/S",
        wallet_type="directional_whale",
        account_value_usd=2_500_000.0,
        total_notional_usd=500_000.0,
        withdrawable_usd=2_000_000.0,
        positions=[
            WhalePosition(
                wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
                label="Systemic L/S",
                symbol="BTC",
                side="LONG",
                size_coins=5.0,
                notional_usd=500_000.0,
                entry_price=100_000.0,
                unrealized_pnl_usd=2_000.0,
            )
        ],
    )
    w_flaky_1 = WhaleWalletSnapshot(
        wallet="0x53f8f390fd4f70941c5d160a964f6893c8dbceff",
        label="DOUBLETOP",
        wallet_type="directional_whale",
        account_value_usd=1_000_000.0,
        total_notional_usd=100_000.0,
        withdrawable_usd=900_000.0,
        positions=[
            WhalePosition(
                wallet="0x53f8f390fd4f70941c5d160a964f6893c8dbceff",
                label="DOUBLETOP",
                symbol="BTC",
                side="LONG",
                size_coins=1.0,
                notional_usd=100_000.0,
                entry_price=100_000.0,
                unrealized_pnl_usd=500.0,
            )
        ],
    )
    snap1 = make_synthetic_snapshot("BTC", whales=[w_dir_1, w_flaky_1], collected_at_utc=t1)

    # Cycle 2: WS new L2 + directional whale +$150k + flaky wallet error
    feed.process_raw_message(
        {
            "channel": "l2Book",
            "data": {
                "coin": "BTC",
                "time": t2_ms,
                "levels": [
                    [{"px": "60500.0", "sz": "5.0", "n": 1}],
                    [{"px": "60510.0", "sz": "4.0", "n": 1}],
                ],
            },
        },
        now_utc=t2,
    )
    ws_obs_2 = feed.drain_orderbook_snapshots()
    ws_win_2 = list(feed.snapshot_and_reset_windows().values())

    w_dir_2 = WhaleWalletSnapshot(
        wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
        label="Systemic L/S",
        wallet_type="directional_whale",
        account_value_usd=2_500_000.0,
        total_notional_usd=650_000.0,
        withdrawable_usd=1_850_000.0,
        positions=[
            WhalePosition(
                wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
                label="Systemic L/S",
                symbol="BTC",
                side="LONG",
                size_coins=6.5,
                notional_usd=650_000.0,
                entry_price=100_000.0,
                unrealized_pnl_usd=4_000.0,
            )
        ],
    )
    w_flaky_2 = WhaleWalletSnapshot(
        wallet="0x53f8f390fd4f70941c5d160a964f6893c8dbceff",
        label="DOUBLETOP",
        wallet_type="directional_whale",
        account_value_usd=0.0,
        total_notional_usd=0.0,
        withdrawable_usd=0.0,
        positions=[],
        fetch_error="HTTP 503",
    )
    deltas_2 = compute_whale_deltas([w_dir_1, w_flaky_1], [w_dir_2, w_flaky_2], observed_at_utc=t2)
    assert len(deltas_2) == 1
    assert deltas_2[0].event_type == "INCREASED"
    assert deltas_2[0].delta_notional_usd == pytest.approx(150_000.0)

    snap2 = make_synthetic_snapshot("BTC", whales=[w_dir_2, w_flaky_2], collected_at_utc=t2)
    snap2.whale_deltas = deltas_2

    snap_db = tmp_path / "combined_snap.db"
    paper_db = tmp_path / "isolated_paper.db"
    with PaperTrader(paper_db) as trader:
        assert trader.get_open_positions() == []

    with SnapshotStore(snap_db) as store:
        store.record_cycle(snap1, ws_orderbooks=ws_obs_1, ws_windows=ws_win_1)
        store.record_cycle(snap2, ws_orderbooks=ws_obs_2, ws_windows=ws_win_2)

        counts = store.get_counts()
        counts_dict = counts.model_dump() if hasattr(counts, "model_dump") else dict(counts)
        assert sum(v for k, v in counts_dict.items() if "cycle" in k.lower()) == 2
        assert sum(v for k, v in counts_dict.items() if "delta" in k.lower()) >= 1

        l2_t1 = call_with_supported_kwargs(store.query_l2_snapshots, symbol="BTC", as_of_ms=t1_ms)
        sources_t1 = {get_attr_or_key(r, "source") for r in l2_t1}
        assert "ws_l2Book" in sources_t1 and "rest_l2Book" in sources_t1
        assert all(get_attr_or_key(r, "timestamp_ms") <= t1_ms for r in l2_t1)

        whales_t1 = call_with_supported_kwargs(store.query_whale_snapshots_at, as_of_ms=t1_ms)
        dir_t1 = [
            w for w in whales_t1
            if str(get_attr_or_key(w, "wallet", "")).lower() == w_dir_1.wallet.lower()
        ]
        assert len(dir_t1) == 1
        assert get_attr_or_key(dir_t1[0], "total_notional_usd") == pytest.approx(500_000.0)

        # Replay must decode the stored JSON at bar close, never the later wallet state.
        replay = make_synthetic_snapshot(collected_at_utc=t1)
        WalkForwardBacktester(snapshot_store=store)._replay_snapshot_store(replay, replay.markets, t1)
        assert replay.whales, replay.warnings
        wallet = next(w for w in replay.whales if w.wallet == w_dir_1.wallet.upper())
        assert wallet.positions == w_dir_1.positions
        assert wallet.total_notional_usd == pytest.approx(500_000.0)

        whales_t2 = call_with_supported_kwargs(store.query_whale_snapshots_at, as_of_ms=t2_ms)
        dir_t2 = [
            w for w in whales_t2
            if str(get_attr_or_key(w, "wallet", "")).lower() == w_dir_2.wallet.lower()
        ]
        assert len(dir_t2) == 1
        assert get_attr_or_key(dir_t2[0], "total_notional_usd") == pytest.approx(650_000.0)
        flaky_t2 = [
            w for w in whales_t2
            if str(get_attr_or_key(w, "wallet", "")).lower() == w_flaky_2.wallet.lower()
        ]
        assert len(flaky_t2) == 1
        assert get_attr_or_key(flaky_t2[0], "fetch_error") == "HTTP 503"

    with PaperTrader(paper_db) as trader_reopened:
        assert trader_reopened.get_closed_trades() == []


# ===========================================================================
# R3: Cross-Feature R3 Integration (2 tests)
# ===========================================================================


def test_r3_desk_riskgate_copilot_papertrader_full_lifecycle(tmp_path: Path) -> None:
    db_file = tmp_path / "r3_lifecycle.db"
    t0 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    snap = make_synthetic_snapshot("BTC", direction="bullish", regime="trending", imbalance_ratio=0.35, collected_at_utc=t0)
    desk = AITradingDesk(mode="deterministic", strategy_profile="regime_filtered")
    gate = RiskGate(RiskConfig())

    with PaperTrader(db_file, initial_balance_usd=10_000.0) as trader:
        copilot = CopilotManager(paper_trader=trader, risk_gate=gate, desk=desk)
        ticket = copilot.prepare_ticket(snap, "BTC", requested_leverage=3.0, now_utc=t0)
        assert ticket.status == "PENDING_CONFIRMATION"
        assert ticket.fincept_prepare_cli_preview is not None
        assert "--prepare-only" in ticket.fincept_prepare_cli_preview

        with pytest.raises(PermissionError, match="LIVE_EXECUTION_BLOCKED"):
            copilot.confirm_ticket(
                ticket_id=ticket.ticket_id,
                confirm_token=ticket.confirm_token,
                current_mark_price=snap.markets["BTC"].mark_price,
                execution_target="live",
                now_utc=t0 + timedelta(seconds=10),
            )

        confirmed, pos = copilot.confirm_ticket(
            ticket_id=ticket.ticket_id,
            confirm_token=ticket.confirm_token,
            current_mark_price=snap.markets["BTC"].mark_price,
            execution_target="paper",
            now_utc=t0 + timedelta(seconds=20),
        )
        assert confirmed.status == "CONFIRMED_PAPER"
        assert pos is not None

        t_stop = t0 + timedelta(minutes=30)
        closed_list = trader.update_mark_to_market(
            {"BTC": pos.stop_loss * 0.99},
            now_utc=t_stop,
        )
        assert len(closed_list) == 1
        assert closed_list[0].close_reason == "STOP_LOSS"

        # Immediate same-side re-entry must be blocked by 360m cooldown
        reentry_dec = gate.evaluate(
            make_valid_proposal("BTC", pos.side),
            trader.get_account_state().equity_usd,
            trader.get_account_state().daily_start_equity_usd,
            trader.get_open_positions(),
            recent_closed_trades=trader.get_closed_trades(),
            eval_time_utc=t_stop + timedelta(minutes=10),
        )
        assert reentry_dec.approved is False
        assert any("cooldown" in r.lower() for r in reentry_dec.rejection_reasons)

    with PaperTrader(db_file) as reopened:
        state = reopened.get_account_state()
        total_realized = sum(t.realized_pnl_usd for t in reopened.get_closed_trades())
        assert state.equity_usd - 10_000.0 == pytest.approx(total_realized, abs=1e-6)


def test_r3_paper_loss_triggers_daily_dd_killswitch_and_blocks_copilot(tmp_path: Path) -> None:
    db_file = tmp_path / "r3_killswitch.db"
    cfg = RiskConfig(max_risk_per_trade_pct=0.02, max_leverage=5.0, min_rr_ratio=2.0)
    gate = RiskGate(cfg)
    desk = AITradingDesk(mode="deterministic", risk_config=cfg, strategy_profile="regime_filtered")
    snap = make_synthetic_snapshot("BTC", direction="bullish", regime="trending", imbalance_ratio=0.35)

    with PaperTrader(db_file, initial_balance_usd=10_000.0) as trader:
        # Execute 3 sequential 2%-risk stop-loss trades spaced > 360m on same UTC day -> > 5% DD
        for step_idx in range(3):
            t_open = datetime(2026, 6, 1, 1 + step_idx * 7, 0, 0, tzinfo=timezone.utc)
            state = trader.get_account_state()
            dec = gate.evaluate(
                make_valid_proposal("BTC", "LONG", entry_price=100.0, stop_loss=95.0, take_profit=110.0),
                state.equity_usd,
                state.daily_start_equity_usd,
                state.open_positions,
                recent_closed_trades=trader.get_closed_trades(),
                eval_time_utc=t_open,
            )
            assert dec.approved is True
            pos = trader.open_position(dec, now_utc=t_open)
            closed = trader.update_mark_to_market({"BTC": 94.0}, now_utc=t_open + timedelta(minutes=15))
            assert len(closed) == 1 and closed[0].position_id == pos.position_id

        copilot = CopilotManager(paper_trader=trader, risk_gate=gate, desk=desk)
        t_final = datetime(2026, 6, 1, 22, 0, 0, tzinfo=timezone.utc)
        blocked_ticket = copilot.prepare_ticket(snap, "BTC", now_utc=t_final)
        assert blocked_ticket.status == "REJECTED_BY_RISK_GATE"
        assert any(
            "kill-switch" in r.lower() or "drawdown" in r.lower()
            for r in blocked_ticket.rejection_reasons
        )

        ds = make_synthetic_dataset(symbols=("BTC",), n_1h_bars=120, regime_pattern="mixed")
        bt_rep = WalkForwardBacktester(strategy_profile="regime_filtered").run(ds, symbols=("BTC",))
        grad = evaluate_graduation_gate(bt_rep, trader.get_stats())
        ks_check = next(c for c in grad.checks if c.name == "paper_kill_switch_clean")
        assert ks_check.passed is False
        assert grad.live_execution_unlocked is False
