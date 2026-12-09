"""Comprehensive unit tests for the local SQLite PaperTrader simulator."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from custom.engine.models import RiskConfig, TradeProposal
from custom.engine.paper_trader import PAPER_TRADING_ONLY, PaperTrader
from custom.engine.risk_gate import RiskGate


def _approved_decision(
    *,
    symbol: str = "BTC",
    side: str = "LONG",
    entry: float = 100.0,
    sl: float = 95.0,
    tp: float = 110.0,
    leverage: float = 3.0,
    equity: float = 10_000.0,
    atr: float = 2.5,
):
    gate = RiskGate(RiskConfig(max_risk_per_trade_pct=0.01, max_leverage=5.0, min_rr_ratio=2.0))
    prop = TradeProposal(
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        entry_price=entry,
        stop_loss=sl,
        take_profit=tp,
        requested_leverage=leverage,
        atr_value=atr,
    )
    decision = gate.evaluate(prop, equity_usd=equity, daily_start_equity_usd=equity, open_positions=[])
    assert decision.approved is True, f"Expected approval, got {decision.rejection_reasons}"
    return decision


# ---------------------------------------------------------------------------
# Safety Invariant & Unapproved Decision Rejection
# ---------------------------------------------------------------------------


def test_paper_trading_only_constant_and_refuses_unapproved_decision() -> None:
    assert PAPER_TRADING_ONLY is True

    gate = RiskGate()
    rejected = gate.evaluate(
        TradeProposal(symbol="BTC", side="PASS"),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert rejected.approved is False

    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0) as trader:
        with pytest.raises(ValueError, match="unapproved"):
            trader.open_position(rejected)


# ---------------------------------------------------------------------------
# Adverse Slippage Direction & Exact Equity Reconciliation
# ---------------------------------------------------------------------------


def test_adverse_slippage_fees_and_exact_equity_reconciliation_long_and_short() -> None:
    # 10 bps slippage (0.1%), 5 bps taker fee (0.05%)
    with PaperTrader(
        db_path=":memory:",
        initial_balance_usd=10_000.0,
        slippage_bps=10.0,
        taker_fee_bps=5.0,
    ) as trader:
        # Trade 1: LONG BTC entry=100, SL=95, TP=110 (size=20 BTC, notional ~$2002)
        dec_long = _approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0, leverage=2.0)
        pos_long = trader.open_position(dec_long, thesis="Long test")

        # Adverse LONG entry slippage -> entry_fill > entry_price
        assert pos_long.entry_fill_price == pytest.approx(100.0 * 1.001)
        assert pos_long.entry_fee_usd == pytest.approx(pos_long.notional_usd * 0.0005)

        # Close LONG at 108 -> adverse exit slippage -> exit_fill < exit_price
        closed_long = trader.close_position(pos_long.position_id, exit_price=108.0, reason="MANUAL")
        assert closed_long.exit_fill_price == pytest.approx(108.0 * 0.999)
        expected_gross_long = (closed_long.exit_fill_price - pos_long.entry_fill_price) * pos_long.size_coins
        expected_net_long = expected_gross_long - closed_long.entry_fee_usd - closed_long.exit_fee_usd
        assert closed_long.gross_pnl_usd == pytest.approx(expected_gross_long)
        assert closed_long.realized_pnl_usd == pytest.approx(expected_net_long)
        assert closed_long.total_fee_usd == pytest.approx(closed_long.entry_fee_usd + closed_long.exit_fee_usd)

        # Trade 2: SHORT ETH entry=200, SL=210, TP=180
        state_mid = trader.get_account_state()
        dec_short = _approved_decision(
            symbol="ETH",
            side="SHORT",
            entry=200.0,
            sl=210.0,
            tp=180.0,
            leverage=2.0,
            equity=state_mid.equity_usd,
            atr=5.0,
        )
        pos_short = trader.open_position(dec_short, thesis="Short test")

        # Adverse SHORT entry slippage -> entry_fill < entry_price
        assert pos_short.entry_fill_price == pytest.approx(200.0 * 0.999)

        # Close SHORT at 205 (loss) -> adverse exit slippage -> exit_fill > exit_price
        closed_short = trader.close_position(pos_short.position_id, exit_price=205.0, reason="MANUAL")
        assert closed_short.exit_fill_price == pytest.approx(205.0 * 1.001)
        expected_gross_short = (pos_short.entry_fill_price - closed_short.exit_fill_price) * pos_short.size_coins
        expected_net_short = expected_gross_short - closed_short.entry_fee_usd - closed_short.exit_fee_usd
        assert closed_short.realized_pnl_usd == pytest.approx(expected_net_short)

        # Exact accounting reconciliation: final_equity - initial_equity == sum(net_realized_pnl)
        final_state = trader.get_account_state()
        total_realized = closed_long.realized_pnl_usd + closed_short.realized_pnl_usd
        assert final_state.open_positions == []
        assert final_state.equity_usd - 10_000.0 == pytest.approx(total_realized, abs=1e-6)
        assert final_state.cash_balance_usd == pytest.approx(final_state.equity_usd, abs=1e-6)


# ---------------------------------------------------------------------------
# Mark-to-Market Unrealized PnL & Auto-Close Triggers (SL, TP, LIQUIDATION)
# ---------------------------------------------------------------------------


def test_mtm_and_auto_close_triggers_long_sl_tp_liquidation() -> None:
    # 1) LONG STOP_LOSS & unrealized PnL update
    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0, slippage_bps=0.0, taker_fee_bps=5.0) as t1:
        pos = t1.open_position(_approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0))
        # Intermediate mark inside range -> no close, uPnL updated
        closed_mid = t1.update_mark_to_market({"BTC": 103.0})
        assert closed_mid == []
        open_pos = t1.get_open_positions()[0]
        assert open_pos.mark_price == pytest.approx(103.0)
        assert open_pos.unrealized_pnl_usd == pytest.approx((103.0 - 100.0) * pos.size_coins)

        # Cross SL -> STOP_LOSS
        closed_sl = t1.update_mark_to_market({"BTC": 94.5})
        assert len(closed_sl) == 1
        assert closed_sl[0].close_reason == "STOP_LOSS"
        assert t1.get_open_positions() == []

    # 2) LONG TAKE_PROFIT
    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0, slippage_bps=0.0, taker_fee_bps=5.0) as t2:
        t2.open_position(_approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0))
        closed_tp = t2.update_mark_to_market({"BTC": 111.0})
        assert len(closed_tp) == 1
        assert closed_tp[0].close_reason == "TAKE_PROFIT"
        assert closed_tp[0].realized_pnl_usd > 0.0

    # 3) LONG LIQUIDATION (takes precedence over SL on massive gap down + bankruptcy cap reconciles)
    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0, slippage_bps=5.0, taker_fee_bps=5.0) as t3:
        pos = t3.open_position(_approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0, leverage=3.0))
        # Gap well below liquidation (~67.17) down to 50.0 -> isolated bankruptcy cap triggers
        closed_liq = t3.update_mark_to_market({"BTC": 50.0})
        assert len(closed_liq) == 1
        assert closed_liq[0].close_reason == "LIQUIDATION"
        assert closed_liq[0].bankruptcy_capped is True
        # Accounting identity MUST still hold exactly!
        state = t3.get_account_state()
        assert state.equity_usd - 10_000.0 == pytest.approx(closed_liq[0].realized_pnl_usd, abs=1e-6)


def test_mtm_and_auto_close_triggers_short_sl_tp_liquidation() -> None:
    # 1) SHORT STOP_LOSS
    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0, slippage_bps=0.0, taker_fee_bps=5.0) as t1:
        t1.open_position(_approved_decision(symbol="ETH", side="SHORT", entry=100.0, sl=105.0, tp=90.0))
        closed = t1.update_mark_to_market({"ETH": 106.0})
        assert len(closed) == 1
        assert closed[0].close_reason == "STOP_LOSS"
        assert closed[0].realized_pnl_usd < 0.0

    # 2) SHORT TAKE_PROFIT
    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0, slippage_bps=0.0, taker_fee_bps=5.0) as t2:
        t2.open_position(_approved_decision(symbol="ETH", side="SHORT", entry=100.0, sl=105.0, tp=90.0))
        closed = t2.update_mark_to_market({"ETH": 89.0})
        assert len(closed) == 1
        assert closed[0].close_reason == "TAKE_PROFIT"
        assert closed[0].realized_pnl_usd > 0.0

    # 3) SHORT LIQUIDATION (above ~132.83 at 3x)
    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0, slippage_bps=5.0, taker_fee_bps=5.0) as t3:
        t3.open_position(_approved_decision(symbol="ETH", side="SHORT", entry=100.0, sl=105.0, tp=90.0, leverage=3.0))
        closed = t3.update_mark_to_market({"ETH": 140.0})
        assert len(closed) == 1
        assert closed[0].close_reason == "LIQUIDATION"
        state = t3.get_account_state()
        assert state.equity_usd - 10_000.0 == pytest.approx(closed[0].realized_pnl_usd, abs=1e-6)


# ---------------------------------------------------------------------------
# Honest Stats Calculation, Empty Journal, & Strict JSON Safety
# ---------------------------------------------------------------------------


def test_honest_stats_empty_journal_wins_only_and_mixed_trades() -> None:
    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0, slippage_bps=0.0, taker_fee_bps=5.0) as trader:
        # Empty journal: zero ZeroDivisionError, profit_factor is None, strict JSON clean
        empty_stats = trader.get_stats()
        assert empty_stats.total_trades == 0
        assert empty_stats.win_rate_pct == 0.0
        assert empty_stats.profit_factor is None
        assert empty_stats.profit_factor_note == "no_closed_trades"
        assert empty_stats.max_drawdown_pct == 0.0
        assert empty_stats.total_fees_usd == 0.0
        json.loads(empty_stats.model_dump_json(), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))

        # 1 winning trade -> profit_factor still None ("no_losses_yet_unbounded"), no Infinity!
        p1 = trader.open_position(_approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0))
        t1 = trader.close_position(p1.position_id, exit_price=110.0, reason="TAKE_PROFIT")
        stats_win_only = trader.get_stats()
        assert stats_win_only.total_trades == 1
        assert stats_win_only.wins == 1
        assert stats_win_only.losses == 0
        assert stats_win_only.win_rate_pct == pytest.approx(100.0)
        assert stats_win_only.profit_factor is None
        assert stats_win_only.profit_factor_note == "no_losses_yet_unbounded"
        json.loads(stats_win_only.model_dump_json(), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))

        # 2nd trade is a loss -> profit_factor computed, max_drawdown_pct > 0
        eq_before_loss = trader.get_account_state().equity_usd
        p2 = trader.open_position(
            _approved_decision(symbol="ETH", side="LONG", entry=100.0, sl=95.0, tp=110.0, equity=eq_before_loss)
        )
        t2 = trader.close_position(p2.position_id, exit_price=95.0, reason="STOP_LOSS")

        stats_mixed = trader.get_stats()
        assert stats_mixed.total_trades == 2
        assert stats_mixed.wins == 1
        assert stats_mixed.losses == 1
        assert stats_mixed.win_rate_pct == pytest.approx(50.0)
        expected_pf = t1.realized_pnl_usd / abs(t2.realized_pnl_usd)
        assert stats_mixed.profit_factor == pytest.approx(expected_pf)
        assert stats_mixed.profit_factor_note == "computed"
        assert stats_mixed.total_fees_usd == pytest.approx(t1.total_fee_usd + t2.total_fee_usd)
        assert stats_mixed.max_drawdown_pct > 0.0
        assert stats_mixed.net_realized_pnl_usd == pytest.approx(t1.realized_pnl_usd + t2.realized_pnl_usd)
        assert stats_mixed.current_equity_usd - 10_000.0 == pytest.approx(stats_mixed.net_realized_pnl_usd, abs=1e-6)


# ---------------------------------------------------------------------------
# SQLite Persistence Across Engine Re-Instantiation & UTC Day Rollover
# ---------------------------------------------------------------------------


def test_sqlite_persistence_across_reinstantiation_and_utc_day_rollover(tmp_path: Path) -> None:
    db_file = tmp_path / "paper_test.db"
    day1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    day2 = datetime(2026, 6, 2, 10, 0, 0, tzinfo=timezone.utc)

    with PaperTrader(db_path=db_file, initial_balance_usd=10_000.0, slippage_bps=0.0, taker_fee_bps=5.0) as t1:
        pos = t1.open_position(
            _approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0),
            thesis="Persist test",
            now_utc=day1,
        )
        pos_id = pos.position_id

    # Re-instantiate fresh PaperTrader against the same SQLite DB
    with PaperTrader(db_path=db_file, initial_balance_usd=99_999.0, slippage_bps=0.0, taker_fee_bps=5.0) as t2:
        state = t2.get_account_state()
        # Original initial_balance_usd (10k) preserved from DB, not overwritten by constructor default
        assert state.initial_balance_usd == pytest.approx(10_000.0)
        assert len(state.open_positions) == 1
        assert state.open_positions[0].position_id == pos_id
        assert state.open_positions[0].thesis == "Persist test"

        # Duplicate symbol guard persists across restarts
        with pytest.raises(ValueError, match="Duplicate open paper position"):
            t2.open_position(
                _approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0),
                now_utc=day1,
            )

        # Day-2 stop-loss rollover: Day-2 daily_start_equity is pre-loss equity, so Day-2 drawdown > 0
        closed = t2.update_mark_to_market({"BTC": 95.0}, now_utc=day2)
        assert len(closed) == 1
        state_day2 = t2.get_account_state()
        assert state_day2.daily_date_utc == "2026-06-02"
        assert state_day2.daily_drawdown_pct > 0.0

    # Re-open a third time and verify closed trade + equity curve persisted
    with PaperTrader(db_path=db_file) as t3:
        assert t3.get_open_positions() == []
        trades = t3.get_closed_trades()
        assert len(trades) == 1
        assert trades[0].position_id == pos_id
        assert trades[0].close_reason == "STOP_LOSS"
        assert len(t3.get_equity_curve()) >= 3
