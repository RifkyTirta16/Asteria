"""Comprehensive edge-case unit tests for the hardcoded deterministic RiskGate."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from custom.engine.models import PaperPosition, RiskConfig, TradeProposal
from custom.engine.risk_gate import RiskGate, estimate_isolated_liquidation_price


def _make_open_position(
    symbol: str = "ETH",
    side: str = "LONG",
    notional_usd: float = 5_000.0,
    leverage: float = 2.0,
) -> PaperPosition:
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    return PaperPosition(
        position_id=f"PAPER-{symbol}-0001",
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        size_coins=notional_usd / 2500.0,
        entry_price=2500.0,
        entry_fill_price=2501.25,
        mark_price=2500.0,
        stop_loss=2400.0 if side == "LONG" else 2600.0,
        take_profit=2700.0 if side == "LONG" else 2300.0,
        liquidation_price=1262.5 if side == "LONG" else 3737.5,
        leverage=leverage,
        notional_usd=notional_usd,
        margin_locked_usd=notional_usd / leverage,
        entry_fee_usd=2.5,
        unrealized_pnl_usd=0.0,
        opened_at_utc=now,
        updated_at_utc=now,
    )


def _valid_long_proposal(**overrides) -> TradeProposal:
    base = dict(
        symbol="BTC",
        side="LONG",
        entry_price=100_000.0,
        stop_loss=98_000.0,     # $2,000 stop (2% of entry, 1.0x ATR)
        take_profit=104_000.0,  # $4,000 target (exact 2.0 R:R)
        requested_leverage=3.0,
        atr_value=2_000.0,
        atr_timeframe="1h",
        thesis="Valid LONG test setup",
    )
    base.update(overrides)
    return TradeProposal(**base)


def _valid_short_proposal(**overrides) -> TradeProposal:
    base = dict(
        symbol="SOL",
        side="SHORT",
        entry_price=100.0,
        stop_loss=103.0,     # $3 stop (3% of entry, 1.5x ATR)
        take_profit=92.5,    # $7.5 target (2.5 R:R)
        requested_leverage=3.0,
        atr_value=2.0,
        atr_timeframe="1h",
        thesis="Valid SHORT test setup",
    )
    base.update(overrides)
    return TradeProposal(**base)


# ---------------------------------------------------------------------------
# RiskConfig Hard-Bound Validation Tests
# ---------------------------------------------------------------------------


def test_risk_config_hard_caps_reject_unsafe_values() -> None:
    # Risk > 2% hard cap rejected
    with pytest.raises(ValidationError):
        RiskConfig(max_risk_per_trade_pct=0.025)
    with pytest.raises(ValidationError):
        RiskConfig(max_risk_per_trade_pct=0.0)
    # R:R floor < 2.0 rejected
    with pytest.raises(ValidationError):
        RiskConfig(min_rr_ratio=1.5)
    # Leverage > 10x or < 1x rejected
    with pytest.raises(ValidationError):
        RiskConfig(max_leverage=15.0)
    with pytest.raises(ValidationError):
        RiskConfig(max_leverage=0.5)
    # Max risk == 2% allowed
    cfg = RiskConfig(max_risk_per_trade_pct=0.02)
    assert cfg.max_risk_per_trade_pct == pytest.approx(0.02)


# ---------------------------------------------------------------------------
# Valid LONG & SHORT Approval + Exact Numeric Sizing Assertions
# ---------------------------------------------------------------------------


def test_valid_long_setup_approved_with_exact_math() -> None:
    gate = RiskGate(RiskConfig(max_risk_per_trade_pct=0.01, max_leverage=5.0, min_rr_ratio=2.0))
    proposal = _valid_long_proposal()

    decision = gate.evaluate(
        proposal=proposal,
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        current_funding_hourly=0.00001,
    )

    assert decision.approved is True
    assert decision.rejection_reasons == []
    assert decision.kill_switch_triggered is False
    assert decision.leverage_clamped is False

    # Risk budget = 1% of $10,000 = $100; stop distance = $2,000 -> size = 0.05 BTC
    assert decision.rr_ratio == pytest.approx(2.0)
    assert decision.stop_distance_usd == pytest.approx(2_000.0)
    assert decision.stop_distance_pct == pytest.approx(0.02)
    assert decision.risk_budget_usd == pytest.approx(100.0)
    assert decision.position_size_coins == pytest.approx(0.05)
    assert decision.notional_usd == pytest.approx(5_000.0)
    assert decision.actual_risk_usd == pytest.approx(100.0)
    assert decision.actual_risk_pct == pytest.approx(0.01)
    assert decision.effective_leverage == pytest.approx(3.0)
    assert decision.margin_required_usd == pytest.approx(5_000.0 / 3.0)
    assert decision.account_leverage == pytest.approx(0.5)

    expected_liq = estimate_isolated_liquidation_price(100_000.0, "LONG", 3.0, 0.005)
    assert decision.estimated_liquidation_price == pytest.approx(expected_liq)
    expected_buf = 1.0 - (2_000.0 / (100_000.0 - expected_liq))
    assert decision.liquidation_buffer_pct == pytest.approx(expected_buf)
    assert decision.liquidation_buffer_pct >= 0.25


def test_valid_short_setup_approved_with_exact_math() -> None:
    gate = RiskGate(RiskConfig(max_risk_per_trade_pct=0.01, max_leverage=5.0, min_rr_ratio=2.0))
    proposal = _valid_short_proposal()

    decision = gate.evaluate(
        proposal=proposal,
        equity_usd=20_000.0,
        daily_start_equity_usd=20_000.0,
        open_positions=[],
        current_funding_hourly=0.00005,  # Positive funding is favorable for SHORT
    )

    assert decision.approved is True
    assert decision.rejection_reasons == []
    # Risk budget = $200, stop_dist = $3 -> size = 66.6666667 SOL, notional = $6,666.67
    assert decision.rr_ratio == pytest.approx(2.5)
    assert decision.actual_risk_usd == pytest.approx(200.0)
    assert decision.actual_risk_pct == pytest.approx(0.01)
    assert decision.position_size_coins == pytest.approx(200.0 / 3.0)
    assert decision.notional_usd == pytest.approx((200.0 / 3.0) * 100.0)
    assert decision.margin_required_usd == pytest.approx(decision.notional_usd / 3.0)

    expected_liq = estimate_isolated_liquidation_price(100.0, "SHORT", 3.0, 0.005)
    assert decision.estimated_liquidation_price == pytest.approx(expected_liq)
    assert decision.estimated_liquidation_price > proposal.stop_loss


# ---------------------------------------------------------------------------
# Stop-Loss, Take-Profit, and R:R Rejection Edge Cases
# ---------------------------------------------------------------------------


def test_missing_stop_loss_rejected() -> None:
    gate = RiskGate()
    decision = gate.evaluate(
        _valid_long_proposal(stop_loss=None),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert decision.approved is False
    assert any("stop-loss is missing" in r.lower() for r in decision.rejection_reasons)


def test_wrong_side_stop_loss_rejected_long_and_short() -> None:
    gate = RiskGate()

    # LONG with SL == entry and SL > entry
    for bad_sl in (100_000.0, 101_000.0):
        dec = gate.evaluate(
            _valid_long_proposal(stop_loss=bad_sl),
            equity_usd=10_000.0,
            daily_start_equity_usd=10_000.0,
            open_positions=[],
        )
        assert dec.approved is False
        assert any("wrong-side stop-loss for long" in r.lower() for r in dec.rejection_reasons)

    # SHORT with SL == entry and SL < entry
    for bad_sl in (100.0, 99.0):
        dec = gate.evaluate(
            _valid_short_proposal(stop_loss=bad_sl),
            equity_usd=10_000.0,
            daily_start_equity_usd=10_000.0,
            open_positions=[],
        )
        assert dec.approved is False
        assert any("wrong-side stop-loss for short" in r.lower() for r in dec.rejection_reasons)


def test_wrong_side_take_profit_rejected_long_and_short() -> None:
    gate = RiskGate()

    dec_long = gate.evaluate(
        _valid_long_proposal(take_profit=99_000.0),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_long.approved is False
    assert any("wrong-side take-profit for long" in r.lower() for r in dec_long.rejection_reasons)

    dec_short = gate.evaluate(
        _valid_short_proposal(take_profit=101.0),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_short.approved is False
    assert any("wrong-side take-profit for short" in r.lower() for r in dec_short.rejection_reasons)


def test_rr_below_2_rejected_and_exact_2_passes() -> None:
    gate = RiskGate(RiskConfig(min_rr_ratio=2.0))

    # Stop = $2,000, Reward = $3,980 -> R:R = 1.99 -> REJECTED
    dec_low = gate.evaluate(
        _valid_long_proposal(take_profit=103_980.0),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_low.approved is False
    assert dec_low.rr_ratio == pytest.approx(1.99)
    assert any("reward-to-risk" in r.lower() for r in dec_low.rejection_reasons)

    # Stop = $2,000, Reward = $4,000 -> R:R == 2.00 -> APPROVED
    dec_exact = gate.evaluate(
        _valid_long_proposal(take_profit=104_000.0),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_exact.approved is True
    assert dec_exact.rr_ratio == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# ATR Noise-Trap Floor & Leverage Cap / Clamp Tests
# ---------------------------------------------------------------------------


def test_ultra_tight_stop_below_half_atr_rejected() -> None:
    gate = RiskGate()
    # ATR = 2000 -> 0.5x ATR = 1000; stop distance = 800 (0.4x ATR) -> REJECTED
    dec = gate.evaluate(
        _valid_long_proposal(stop_loss=99_200.0, take_profit=102_000.0, atr_value=2_000.0),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec.approved is False
    assert any("too tight" in r.lower() and "atr" in r.lower() for r in dec.rejection_reasons)

    # Wide stop (> 4x ATR) warns without rejecting (as long as liq buffer holds)
    dec_wide = gate.evaluate(
        _valid_long_proposal(
            stop_loss=95_000.0,
            take_profit=110_000.0,
            atr_value=1_000.0,
            requested_leverage=2.0,
        ),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_wide.approved is True
    assert any("unusually wide" in w.lower() for w in dec_wide.warnings)


def test_leverage_cap_exceeded_rejected() -> None:
    gate = RiskGate(RiskConfig(max_leverage=5.0))
    dec = gate.evaluate(
        _valid_long_proposal(requested_leverage=6.0),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec.approved is False
    assert any("exceeds max_leverage" in r.lower() for r in dec.rejection_reasons)

    dec_sub1 = gate.evaluate(
        _valid_long_proposal(requested_leverage=0.5),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_sub1.approved is False
    assert any(">= 1.0x" in r.lower() for r in dec_sub1.rejection_reasons)


def test_leverage_clamp_scales_down_tight_valid_stop() -> None:
    # Equity $10k, risk 1% ($100), leverage 3x -> max notional = $30k.
    # Entry $100, SL $99.80 (stop = $0.20 = 0.2%, ATR = $0.20 -> 1.0x ATR ok)
    # Raw size = $100 / $0.20 = 500 coins -> raw notional = $50k > $30k cap!
    # Must clamp to $30k notional (300 coins), actual risk = $60 (0.6% <= 1%).
    # Pass entry_fee_slippage_buffer_pct=0.0 here to isolate pure leverage-clamp math
    # (the default 0.2% fee/slippage cash-buffer rejection is tested in test_phase2_engine.py).
    gate = RiskGate(
        RiskConfig(
            max_risk_per_trade_pct=0.01,
            max_leverage=5.0,
            entry_fee_slippage_buffer_pct=0.0,
        )
    )
    prop = TradeProposal(
        symbol="BTC",
        side="LONG",
        entry_price=100.0,
        stop_loss=99.80,
        take_profit=100.50,  # 2.5 R:R
        requested_leverage=3.0,
        atr_value=0.20,
    )
    dec = gate.evaluate(prop, equity_usd=10_000.0, daily_start_equity_usd=10_000.0, open_positions=[])
    assert dec.approved is True
    assert dec.leverage_clamped is True
    assert dec.notional_usd == pytest.approx(30_000.0)
    assert dec.position_size_coins == pytest.approx(300.0)
    assert dec.actual_risk_usd == pytest.approx(60.0)
    assert dec.actual_risk_pct == pytest.approx(0.006)
    assert any("clamped" in w.lower() for w in dec.warnings)


# ---------------------------------------------------------------------------
# Liquidation Buffer Violation Tests (LONG & SHORT)
# ---------------------------------------------------------------------------


def test_liquidation_buffer_violation_rejected_long_and_short() -> None:
    gate = RiskGate(RiskConfig(max_leverage=5.0, min_liquidation_buffer_pct=0.25, maintenance_margin_rate=0.005))

    # At 5x LONG, entry = 100 -> est_liq = 100 * (1 - 0.2 + 0.005) = 80.5 (liq_dist = 19.5)
    # 1) SL behind liquidation (SL = 79.0 < 80.5) -> rejected
    dec_behind = gate.evaluate(
        TradeProposal(
            symbol="BTC",
            side="LONG",
            entry_price=100.0,
            stop_loss=79.0,
            take_profit=145.0,
            requested_leverage=5.0,
            atr_value=10.0,
        ),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_behind.approved is False
    assert any("liquidation buffer violated" in r.lower() for r in dec_behind.rejection_reasons)

    # 2) SL safer than liq (83.0 > 80.5) but buffer = 1 - 17/19.5 = 12.8% < 25% -> rejected
    dec_thin = gate.evaluate(
        TradeProposal(
            symbol="BTC",
            side="LONG",
            entry_price=100.0,
            stop_loss=83.0,
            take_profit=136.0,
            requested_leverage=5.0,
            atr_value=10.0,
        ),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_thin.approved is False
    assert dec_thin.liquidation_buffer_pct is not None and dec_thin.liquidation_buffer_pct < 0.25
    assert any("liquidation buffer too thin" in r.lower() for r in dec_thin.rejection_reasons)

    # 3) SHORT at 5x, entry = 100 -> est_liq = 119.5; SL = 117.0 -> buffer = 1 - 17/19.5 = 12.8% < 25% -> rejected
    dec_short_thin = gate.evaluate(
        TradeProposal(
            symbol="SOL",
            side="SHORT",
            entry_price=100.0,
            stop_loss=117.0,
            take_profit=64.0,
            requested_leverage=5.0,
            atr_value=10.0,
        ),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_short_thin.approved is False
    assert any("liquidation buffer too thin" in r.lower() for r in dec_short_thin.rejection_reasons)


# ---------------------------------------------------------------------------
# Kill-Switch, Portfolio Guards, Funding Guard, and PASS Signal Tests
# ---------------------------------------------------------------------------


def test_daily_drawdown_kill_switch_triggers_at_5_percent() -> None:
    gate = RiskGate(RiskConfig(max_daily_drawdown_pct=0.05))

    # Exact 5.0% drawdown (10000 -> 9500) -> triggered
    dec_exact = gate.evaluate(
        _valid_long_proposal(),
        equity_usd=9_500.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_exact.approved is False
    assert dec_exact.kill_switch_triggered is True
    assert dec_exact.daily_drawdown_pct == pytest.approx(0.05)
    assert any("kill-switch" in r.lower() for r in dec_exact.rejection_reasons)

    # 4.9% drawdown (10000 -> 9510) -> NOT triggered
    dec_below = gate.evaluate(
        _valid_long_proposal(),
        equity_usd=9_510.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
    )
    assert dec_below.approved is True
    assert dec_below.kill_switch_triggered is False


def test_max_open_positions_duplicate_symbol_and_total_exposure_guards() -> None:
    gate = RiskGate(RiskConfig(max_open_positions=2, max_total_exposure_leverage=3.0))

    # Duplicate symbol guard
    dec_dup = gate.evaluate(
        _valid_long_proposal(symbol="BTC"),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[_make_open_position(symbol="BTC", notional_usd=3_000.0)],
    )
    assert dec_dup.approved is False
    assert any("duplicate symbol" in r.lower() for r in dec_dup.rejection_reasons)

    # Max open positions limit (2/2)
    dec_max = gate.evaluate(
        _valid_long_proposal(symbol="BTC"),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[
            _make_open_position(symbol="ETH", notional_usd=3_000.0),
            _make_open_position(symbol="SOL", notional_usd=3_000.0),
        ],
    )
    assert dec_max.approved is False
    assert any("max open positions" in r.lower() for r in dec_max.rejection_reasons)

    # Portfolio total exposure cap exceeded: existing $28k + new $5k = $33k = 3.3x > 3.0x
    dec_exp = gate.evaluate(
        _valid_long_proposal(symbol="BTC"),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[_make_open_position(symbol="ETH", notional_usd=28_000.0, leverage=5.0)],
    )
    assert dec_exp.approved is False
    assert any("total exposure" in r.lower() for r in dec_exp.rejection_reasons)


def test_extreme_adverse_funding_guard() -> None:
    gate = RiskGate(RiskConfig(max_abs_hourly_funding_rate=0.0005))

    # LONG paying +0.06%/hr -> REJECTED
    dec_long_bad = gate.evaluate(
        _valid_long_proposal(),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        current_funding_hourly=0.0006,
    )
    assert dec_long_bad.approved is False
    assert any("extreme adverse funding" in r.lower() for r in dec_long_bad.rejection_reasons)

    # LONG receiving -0.06%/hr (favorable) -> APPROVED
    dec_long_good = gate.evaluate(
        _valid_long_proposal(),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        current_funding_hourly=-0.0006,
    )
    assert dec_long_good.approved is True

    # SHORT paying -0.06%/hr -> REJECTED
    dec_short_bad = gate.evaluate(
        _valid_short_proposal(),
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        current_funding_hourly=-0.0006,
    )
    assert dec_short_bad.approved is False
    assert any("extreme adverse funding" in r.lower() for r in dec_short_bad.rejection_reasons)


def test_pass_signal_rejected_cleanly_and_reports_kill_switch() -> None:
    gate = RiskGate(RiskConfig(max_daily_drawdown_pct=0.05))
    pass_prop = TradeProposal(symbol="BTC", side="PASS")

    dec = gate.evaluate(pass_prop, equity_usd=10_000.0, daily_start_equity_usd=10_000.0, open_positions=[])
    assert dec.approved is False
    assert dec.side == "PASS"
    assert dec.kill_switch_triggered is False
    assert any("pass" in r.lower() for r in dec.rejection_reasons)

    dec_ks = gate.evaluate(pass_prop, equity_usd=9_000.0, daily_start_equity_usd=10_000.0, open_positions=[])
    assert dec_ks.approved is False
    assert dec_ks.kill_switch_triggered is True
    assert len(dec_ks.rejection_reasons) >= 2
