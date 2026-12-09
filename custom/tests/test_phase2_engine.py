"""Phase 2 comprehensive offline tests:
- PaperTrader hourly funding accrual, UTC-hour idempotency, exact reconciliation,
  and Phase-1-to-Phase-2 SQLite ALTER TABLE auto-migration.
- PaperTrader wick-aware MTM (price_ranges) & conservative SL-before-TP precedence.
- RiskGate portfolio correlation/beta guard & fee/slippage cash-buffer guard.
- WalkForwardBacktester strict zero-lookahead guarantee, IS/OOS splits, Buy&Hold,
  fees/funding deductions, and LOW_SAMPLE_SIZE warnings.
- Phase 2 CLI rendering (--backtest at 80 & 140 cols, --backtest --json,
  Panel 2 role tags/deltas/stablecoins, Panel 4 funding).
"""

from __future__ import annotations

import copy
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from custom.cli import build_arg_parser, main, render_backtest_report, run_backtest, run_once
from custom.data.hyperliquid import compute_timeframe_indicators
from custom.data.schemas import (
    Candle,
    ExchangeFlowEvent,
    FundingHistoryPoint,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
    TickPriceWindow,
    WhaleDeltaEvent,
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.models import PaperPosition, RiskConfig, TradeProposal
from custom.engine.paper_trader import PaperTrader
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
# 1. Hourly Funding Accrual, UTC-Hour Idempotency & Exact Accounting Identity
# ---------------------------------------------------------------------------


def test_hourly_funding_accrual_signs_idempotency_and_reconciliation() -> None:
    t_open = datetime(2026, 6, 1, 10, 30, 0, tzinfo=timezone.utc)
    t_same_hour = datetime(2026, 6, 1, 10, 55, 0, tzinfo=timezone.utc)
    t_hr11_a = datetime(2026, 6, 1, 11, 5, 0, tzinfo=timezone.utc)
    t_hr11_b = datetime(2026, 6, 1, 11, 45, 0, tzinfo=timezone.utc)
    t_hr12 = datetime(2026, 6, 1, 12, 10, 0, tzinfo=timezone.utc)
    t_close = datetime(2026, 6, 1, 12, 30, 0, tzinfo=timezone.utc)

    with PaperTrader(db_path=":memory:", initial_balance_usd=10_000.0, slippage_bps=5.0, taker_fee_bps=5.0) as trader:
        pos_long = trader.open_position(
            _approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0),
            now_utc=t_open,
        )
        pos_short = trader.open_position(
            _approved_decision(symbol="ETH", side="SHORT", entry=200.0, sl=210.0, tp=180.0, atr=5.0),
            now_utc=t_open,
        )

        # Still in open hour (10:55Z; opened 10:30Z >= 10:00Z) -> must NOT settle retroactively
        assert trader.apply_funding_rates({"BTC": 0.001, "ETH": 0.001}, {"BTC": 100.0, "ETH": 200.0}, now_utc=t_same_hour) == []

        # Hour 11:00Z with positive funding (+0.1%/hr): LONG pays (-), SHORT receives (+)
        p_hr11 = trader.apply_funding_rates({"BTC": 0.001, "ETH": 0.001}, {"BTC": 100.0, "ETH": 200.0}, now_utc=t_hr11_a)
        assert len(p_hr11) == 2
        by_sym_11 = {p.symbol: p for p in p_hr11}
        assert by_sym_11["BTC"].payment_usd == pytest.approx(-(pos_long.size_coins * 100.0 * 0.001))
        assert by_sym_11["ETH"].payment_usd == pytest.approx(+(pos_short.size_coins * 200.0 * 0.001))

        # Idempotent within the same UTC hour (11:45Z -> 0 new payments!)
        assert trader.apply_funding_rates({"BTC": 0.001, "ETH": 0.001}, {"BTC": 100.0, "ETH": 200.0}, now_utc=t_hr11_b) == []

        # Hour 12:00Z with negative funding (-0.05%/hr): LONG receives (+), SHORT pays (-)
        p_hr12 = trader.apply_funding_rates({"BTC": -0.0005, "ETH": -0.0005}, {"BTC": 105.0, "ETH": 195.0}, now_utc=t_hr12)
        assert len(p_hr12) == 2
        by_sym_12 = {p.symbol: p for p in p_hr12}
        assert by_sym_12["BTC"].payment_usd > 0.0
        assert by_sym_12["ETH"].payment_usd < 0.0

        # Close both positions and assert exact accounting reconciliation
        closed_btc = trader.close_position(pos_long.position_id, exit_price=106.0, reason="MANUAL", now_utc=t_close)
        closed_eth = trader.close_position(pos_short.position_id, exit_price=192.0, reason="MANUAL", now_utc=t_close)

        exp_btc_funding = by_sym_11["BTC"].payment_usd + by_sym_12["BTC"].payment_usd
        exp_eth_funding = by_sym_11["ETH"].payment_usd + by_sym_12["ETH"].payment_usd
        assert closed_btc.total_funding_usd == pytest.approx(exp_btc_funding)
        assert closed_eth.total_funding_usd == pytest.approx(exp_eth_funding)
        assert closed_btc.realized_pnl_usd == pytest.approx(
            closed_btc.gross_pnl_usd - closed_btc.total_fee_usd + exp_btc_funding
        )

        final_state = trader.get_account_state()
        total_realized = closed_btc.realized_pnl_usd + closed_eth.realized_pnl_usd
        assert final_state.equity_usd - 10_000.0 == pytest.approx(total_realized, abs=1e-6)
        assert trader.get_stats().total_funding_usd == pytest.approx(exp_btc_funding + exp_eth_funding)
        assert len(trader.get_funding_payments()) == 4


def test_phase1_to_phase2_sqlite_schema_auto_migration(tmp_path: Path) -> None:
    """Create a raw Phase 1 SQLite DB (missing funding columns/table) and verify lossless migration."""
    db_file = tmp_path / "phase1_legacy.db"
    now_iso = datetime(2026, 6, 1, 9, 30, 0, tzinfo=timezone.utc).isoformat()

    conn = sqlite3.connect(str(db_file))
    with conn:
        conn.execute(
            """
            CREATE TABLE account_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                initial_balance REAL NOT NULL,
                cash_balance REAL NOT NULL,
                daily_start_equity REAL NOT NULL,
                daily_date_utc TEXT NOT NULL,
                peak_equity REAL NOT NULL,
                updated_at_utc TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE open_positions (
                position_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL UNIQUE,
                side TEXT NOT NULL,
                size_coins REAL NOT NULL,
                entry_price REAL NOT NULL,
                entry_fill_price REAL NOT NULL,
                mark_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                take_profit REAL NOT NULL,
                liquidation_price REAL NOT NULL,
                leverage REAL NOT NULL,
                notional_usd REAL NOT NULL,
                margin_locked_usd REAL NOT NULL,
                entry_fee_usd REAL NOT NULL,
                unrealized_pnl_usd REAL NOT NULL,
                thesis TEXT NOT NULL,
                opened_at_utc TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE closed_trades (
                trade_id TEXT PRIMARY KEY,
                position_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                size_coins REAL NOT NULL,
                entry_price REAL NOT NULL,
                entry_fill_price REAL NOT NULL,
                exit_price REAL NOT NULL,
                exit_fill_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                take_profit REAL NOT NULL,
                liquidation_price REAL NOT NULL,
                leverage REAL NOT NULL,
                entry_notional_usd REAL NOT NULL,
                exit_notional_usd REAL NOT NULL,
                margin_locked_usd REAL NOT NULL,
                entry_fee_usd REAL NOT NULL,
                exit_fee_usd REAL NOT NULL,
                total_fee_usd REAL NOT NULL,
                gross_pnl_usd REAL NOT NULL,
                realized_pnl_usd REAL NOT NULL,
                return_on_margin_pct REAL NOT NULL,
                bankruptcy_capped INTEGER NOT NULL,
                close_reason TEXT NOT NULL,
                thesis TEXT NOT NULL,
                opened_at_utc TEXT NOT NULL,
                closed_at_utc TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE equity_snapshots (
                snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_utc TEXT NOT NULL,
                equity_usd REAL NOT NULL,
                cash_balance_usd REAL NOT NULL,
                margin_locked_usd REAL NOT NULL,
                unrealized_pnl_usd REAL NOT NULL,
                event TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO account_meta VALUES (1, 10000.0, 9332.33, 10000.0, '2026-06-01', 10000.0, ?)",
            (now_iso,),
        )
        conn.execute(
            """
            INSERT INTO open_positions VALUES (
                'PAPER-BTC-LEGACY1', 'BTC', 'LONG', 20.0, 100.0, 100.0, 100.0,
                95.0, 110.0, 67.17, 3.0, 2000.0, 666.67, 1.0, 0.0, 'Legacy trade', ?, ?
            )
            """,
            (now_iso, now_iso),
        )
    conn.close()

    # Open migrated DB via Phase 2 PaperTrader -> zero data loss & full funding capability
    with PaperTrader(db_path=db_file) as trader:
        positions = trader.get_open_positions()
        assert len(positions) == 1
        assert positions[0].position_id == "PAPER-BTC-LEGACY1"
        assert positions[0].cumulative_funding_usd == 0.0
        assert positions[0].last_funding_hour_utc is None

        payments = trader.apply_funding_rates(
            {"BTC": 0.0005},
            {"BTC": 100.0},
            now_utc=datetime(2026, 6, 1, 10, 5, 0, tzinfo=timezone.utc),
        )
        assert len(payments) == 1
        assert payments[0].payment_usd == pytest.approx(-1.0)
        assert trader.get_open_positions()[0].cumulative_funding_usd == pytest.approx(-1.0)


# ---------------------------------------------------------------------------
# 2. Wick-Aware Mark-to-Market & Conservative SL-Before-TP Precedence
# ---------------------------------------------------------------------------


def test_wick_aware_mtm_long_and_short_and_conservative_precedence() -> None:
    # 1) LONG: intra-bar wick dips below SL (94.0 <= 95.0) even though close recovers to 102.0 -> STOP_LOSS!
    with PaperTrader(db_path=":memory:", slippage_bps=0.0, taker_fee_bps=0.0) as t1:
        t1.open_position(_approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0))
        closed = t1.update_mark_to_market({"BTC": 102.0}, price_ranges={"BTC": (94.0, 103.0)})
        assert len(closed) == 1
        assert closed[0].close_reason == "STOP_LOSS"
        assert closed[0].exit_price == pytest.approx(95.0)

    # 2) LONG: wild bar hits BOTH SL (94.0 <= 95.0) AND TP (112.0 >= 110.0) -> conservative STOP_LOSS wins!
    with PaperTrader(db_path=":memory:", slippage_bps=0.0, taker_fee_bps=0.0) as t2:
        t2.open_position(_approved_decision(symbol="BTC", side="LONG", entry=100.0, sl=95.0, tp=110.0))
        closed = t2.update_mark_to_market({"BTC": 111.0}, price_ranges={"BTC": (94.0, 112.0)})
        assert len(closed) == 1
        assert closed[0].close_reason == "STOP_LOSS"

    # 3) SHORT: intra-bar wick spikes above SL (106.0 >= 105.0) while close drops to 88.0 (past TP=90.0) -> STOP_LOSS wins!
    with PaperTrader(db_path=":memory:", slippage_bps=0.0, taker_fee_bps=0.0) as t3:
        t3.open_position(_approved_decision(symbol="ETH", side="SHORT", entry=100.0, sl=105.0, tp=90.0))
        closed = t3.update_mark_to_market({"ETH": 88.0}, price_ranges={"ETH": (87.0, 106.0)})
        assert len(closed) == 1
        assert closed[0].close_reason == "STOP_LOSS"
        assert closed[0].exit_price == pytest.approx(105.0)

    # 4) SHORT: clean TP wick without hitting SL -> TAKE_PROFIT!
    with PaperTrader(db_path=":memory:", slippage_bps=0.0, taker_fee_bps=0.0) as t4:
        t4.open_position(_approved_decision(symbol="ETH", side="SHORT", entry=100.0, sl=105.0, tp=90.0))
        closed = t4.update_mark_to_market({"ETH": 93.0}, price_ranges={"ETH": (89.5, 102.0)})
        assert len(closed) == 1
        assert closed[0].close_reason == "TAKE_PROFIT"
        assert closed[0].exit_price == pytest.approx(90.0)


# ---------------------------------------------------------------------------
# 3. RiskGate Portfolio Correlation/Beta Guard & Fee-Buffer Guard
# ---------------------------------------------------------------------------


def _make_pos(symbol: str, side: str, entry: float, sl: float, size: float, leverage: float = 3.0) -> PaperPosition:
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    notional = entry * size
    return PaperPosition(
        position_id=f"PAPER-{symbol}-1",
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        size_coins=size,
        entry_price=entry,
        entry_fill_price=entry,
        mark_price=entry,
        stop_loss=sl,
        take_profit=entry * (1.1 if side == "LONG" else 0.9),
        liquidation_price=entry * (0.68 if side == "LONG" else 1.32),
        leverage=leverage,
        notional_usd=notional,
        margin_locked_usd=notional / leverage,
        entry_fee_usd=1.0,
        opened_at_utc=now,
        updated_at_utc=now,
    )


def test_risk_gate_correlation_beta_guard_and_fee_buffer() -> None:
    cfg = RiskConfig(
        max_risk_per_trade_pct=0.01,
        max_open_positions=5,
        max_same_direction_correlated_positions=2,
        max_correlated_direction_risk_pct=0.02,
        entry_fee_slippage_buffer_pct=0.002,
    )
    gate = RiskGate(cfg)

    btc_long = _make_pos("BTC", "LONG", entry=100.0, sl=95.0, size=15.0)  # $75 risk (0.75%)
    eth_long = _make_pos("ETH", "LONG", entry=100.0, sl=95.0, size=15.0)  # $75 risk (0.75%)

    # 1) 3rd same-direction correlated major (SOL LONG) -> REJECTED by cluster count limit (2/2)!
    sol_long = TradeProposal(
        symbol="SOL", side="LONG", entry_price=100.0, stop_loss=95.0, take_profit=110.0,
        requested_leverage=3.0, atr_value=2.5,
    )
    dec_3rd = gate.evaluate(sol_long, equity_usd=10_000.0, daily_start_equity_usd=10_000.0, open_positions=[btc_long, eth_long])
    assert dec_3rd.approved is False
    assert any("correlated cluster limit" in r.lower() for r in dec_3rd.rejection_reasons)

    # 2) Opposite-direction hedge (SOL SHORT) while BTC+ETH LONG are open -> ALLOWED!
    sol_short = TradeProposal(
        symbol="SOL", side="SHORT", entry_price=100.0, stop_loss=105.0, take_profit=90.0,
        requested_leverage=3.0, atr_value=2.5,
    )
    dec_hedge = gate.evaluate(sol_short, equity_usd=10_000.0, daily_start_equity_usd=10_000.0, open_positions=[btc_long, eth_long])
    assert dec_hedge.approved is True

    # 3) Combined correlated risk cap exceeded: 1 BTC LONG with $150 risk (1.5%) + ETH LONG $100 risk (1.0%) = 2.5% > 2.0% -> REJECTED!
    btc_big_risk = _make_pos("BTC", "LONG", entry=100.0, sl=90.0, size=15.0)  # $150 risk
    eth_long_prop = TradeProposal(
        symbol="ETH", side="LONG", entry_price=100.0, stop_loss=95.0, take_profit=110.0,
        requested_leverage=3.0, atr_value=2.5,
    )
    dec_risk_cap = gate.evaluate(eth_long_prop, equity_usd=10_000.0, daily_start_equity_usd=10_000.0, open_positions=[btc_big_risk])
    assert dec_risk_cap.approved is False
    assert any("correlated direction risk cap" in r.lower() for r in dec_risk_cap.rejection_reasons)

    # 4) Fee & slippage cash-buffer guard: 100%-equity-clamped trade ($30k @ 3x = $10k margin + $60 buffer > $10k) -> REJECTED!
    clamped_prop = TradeProposal(
        symbol="BTC", side="LONG", entry_price=100.0, stop_loss=99.80, take_profit=100.50,
        requested_leverage=3.0, atr_value=0.20,
    )
    dec_fee_buf = gate.evaluate(clamped_prop, equity_usd=10_000.0, daily_start_equity_usd=10_000.0, open_positions=[])
    assert dec_fee_buf.approved is False
    assert dec_fee_buf.leverage_clamped is True
    assert any("margin+fee capacity" in r.lower() for r in dec_fee_buf.rejection_reasons)


# ---------------------------------------------------------------------------
# 4. WalkForwardBacktester: Strict Zero-Lookahead, IS/OOS, Buy&Hold, Costs
# ---------------------------------------------------------------------------


def _build_synthetic_backtest_dataset(n_1h_bars: int = 160) -> dict[str, dict[str, Any]]:
    """Create deterministic trending + pullback 1h/4h/15m candles & hourly funding."""
    hour_ms = 3_600_000
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % (4 * hour_ms))

    # Construct 1h price path: steady rally, pullback, continuation so trades open & close cleanly
    prices_1h: list[float] = []
    px = 100.0
    for i in range(n_1h_bars):
        if i < 90:
            px += 0.60
        elif i < 105:
            px -= 1.50
        elif i < 140:
            px += 0.90
        else:
            px -= 1.20
        prices_1h.append(max(20.0, px))

    candles_1h: list[Candle] = []
    funding: list[FundingHistoryPoint] = []
    for i, close in enumerate(prices_1h):
        open_px = prices_1h[i - 1] if i > 0 else close
        candles_1h.append(
            Candle(
                timestamp_ms=t0 + i * hour_ms,
                open=open_px,
                high=max(open_px, close) + 1.0,
                low=min(open_px, close) - 1.0,
                close=close,
                volume=1_000.0,
            )
        )
        funding.append(
            FundingHistoryPoint(
                symbol="SOL",
                timestamp_ms=t0 + i * hour_ms,
                funding_rate_hourly=0.0001,  # +0.01%/hr
            )
        )

    # Prepend 60 historical 4h warmup bars before t0, then aggregate 4h bars from 1h
    candles_4h: list[Candle] = []
    for k in range(60, 0, -1):
        base = 70.0 + (60 - k) * 0.5
        candles_4h.append(
            Candle(
                timestamp_ms=t0 - k * 4 * hour_ms,
                open=base, high=base + 1.5, low=base - 1.5, close=base + 0.5, volume=4_000.0,
            )
        )
    for idx in range(0, len(candles_1h) - 3, 4):
        chunk = candles_1h[idx : idx + 4]
        candles_4h.append(
            Candle(
                timestamp_ms=chunk[0].timestamp_ms,
                open=chunk[0].open,
                high=max(c.high for c in chunk),
                low=min(c.low for c in chunk),
                close=chunk[-1].close,
                volume=sum(c.volume for c in chunk),
            )
        )

    # Generate 15m bars inside each 1h bar
    candles_15m: list[Candle] = []
    for c in candles_1h:
        for q in range(4):
            sub_px = c.open + (c.close - c.open) * ((q + 1) / 4.0)
            candles_15m.append(
                Candle(
                    timestamp_ms=c.timestamp_ms + q * 900_000,
                    open=sub_px, high=sub_px + 0.3, low=sub_px - 0.3, close=sub_px, volume=250.0,
                )
            )

    return {"SOL": {"candles": {"15m": candles_15m, "1h": candles_1h, "4h": candles_4h}, "funding": funding}}


def test_walk_forward_backtester_zero_lookahead_and_honest_reporting() -> None:
    dataset_a = _build_synthetic_backtest_dataset(n_1h_bars=160)
    bt = WalkForwardBacktester(
        initial_balance_usd=10_000.0,
        slippage_bps=5.0,
        taker_fee_bps=5.0,
        train_ratio=0.6,
        warmup_bars=55,
        close_open_at_end=False,
    )
    report_a = bt.run(dataset_a, symbols=["SOL"])

    assert report_a.symbols == ["SOL"]
    assert report_a.overall.bars_evaluated == 160 - 55
    assert report_a.in_sample.bars_evaluated + report_a.out_of_sample.bars_evaluated == report_a.overall.bars_evaluated
    assert report_a.overall.total_trades >= 1
    assert report_a.overall.total_fees_usd > 0.0
    assert "SOL" in report_a.per_symbol_buy_and_hold_pct
    assert any("LOW_SAMPLE_SIZE" in w for w in report_a.overall.warnings)
    assert any("Zero-lookahead" in n for n in report_a.notes)
    assert any("historical L2" in n for n in report_a.notes)

    # Strict JSON safety (no NaN/Infinity)
    json.loads(report_a.model_dump_json(), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))

    # STRICT ZERO-LOOKAHEAD TEST:
    # Pick cutoff timestamp T_cut (bar index 115) and mutate ALL candles & funding strictly after T_cut
    # to extreme crash/moon values. Every trade closed on or before T_cut + 1h MUST be bit-for-bit identical!
    cutoff_bar_ts = dataset_a["SOL"]["candles"]["1h"][115].timestamp_ms
    cutoff_dt = datetime.fromtimestamp((cutoff_bar_ts + 3_600_000) / 1000.0, tz=timezone.utc)

    dataset_b = copy.deepcopy(dataset_a)
    for tf_key in ("15m", "1h", "4h"):
        mutated: list[Candle] = []
        for c in dataset_b["SOL"]["candles"][tf_key]:
            if c.timestamp_ms > cutoff_bar_ts:
                mutated.append(
                    Candle(
                        timestamp_ms=c.timestamp_ms,
                        open=999.0, high=1200.0, low=5.0, close=10.0, volume=99_999.0,
                    )
                )
            else:
                mutated.append(c)
        dataset_b["SOL"]["candles"][tf_key] = mutated
    dataset_b["SOL"]["funding"] = [
        FundingHistoryPoint(
            symbol=f.symbol,
            timestamp_ms=f.timestamp_ms,
            funding_rate_hourly=-0.01 if f.timestamp_ms > cutoff_bar_ts else f.funding_rate_hourly,
        )
        for f in dataset_b["SOL"]["funding"]
    ]

    report_b = bt.run(dataset_b, symbols=["SOL"])

    trades_a_before = [
        (t.symbol, t.side, t.entry_fill_price, t.exit_fill_price, t.close_reason, t.realized_pnl_usd, t.total_funding_usd)
        for t in report_a.trades_sample
        if t.closed_at_utc <= cutoff_dt
    ]
    trades_b_before = [
        (t.symbol, t.side, t.entry_fill_price, t.exit_fill_price, t.close_reason, t.realized_pnl_usd, t.total_funding_usd)
        for t in report_b.trades_sample
        if t.closed_at_utc <= cutoff_dt
    ]
    assert len(trades_a_before) >= 1, "Expected at least one trade closed before cutoff for lookahead test"
    assert trades_a_before == trades_b_before, "LOOKAHEAD VIOLATION: mutating future bars changed past trades!"


# ---------------------------------------------------------------------------
# 5. Phase 2 CLI Tests: --backtest (80 & 140 cols + --json), Panel 2 Roles/Deltas, Panel 4 Funding
# ---------------------------------------------------------------------------


def test_cli_backtest_rendering_80_and_140_cols_and_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dataset = _build_synthetic_backtest_dataset(n_1h_bars=160)
    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", lambda **kwargs: dataset)

    for width in (80, 140):
        console = Console(width=width, height=50, record=True)
        code = run_backtest(
            symbols=["SOL"],
            days=7,
            train_ratio=0.6,
            leverage=3.0,
            initial_balance_usd=10_000.0,
            as_json=False,
            console=console,
        )
        assert code == 0
        txt = console.export_text()
        assert "WALK-FORWARD BACKTEST" in txt
        assert "IN-SAMPLE" in txt
        assert "OVERALL" in txt
        assert "LOW_SAMPLE_SIZE" in txt
        assert "$…" not in txt, f"Found '$…' truncation in backtest report at width={width}"

    capsys.readouterr()
    code_json = run_backtest(
        symbols=["SOL"],
        days=7,
        train_ratio=0.6,
        leverage=3.0,
        initial_balance_usd=10_000.0,
        as_json=True,
    )
    assert code_json == 0
    payload = json.loads(
        capsys.readouterr().out,
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)),
    )
    assert payload["mode"] == "walk_forward_backtest"
    assert payload["report"]["symbols"] == ["SOL"]


def test_cli_phase2_whale_roles_deltas_stablecoins_funding_and_flag_validation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    parser = build_arg_parser()
    args = parser.parse_args(["--symbols", "SOL", "--ws", "--ws-seconds", "3", "--backtest", "--days", "14", "--train-ratio", "0.7"])
    assert args.ws is True
    assert args.ws_seconds == pytest.approx(3.0)
    assert args.backtest is True
    assert args.days == 14
    assert args.train_ratio == pytest.approx(0.7)

    assert main(["--symbols", "SOL", "--ws-seconds", "0"]) == 2
    assert main(["--symbols", "SOL", "--backtest", "--days", "0"]) == 2
    assert main(["--symbols", "SOL", "--backtest", "--train-ratio", "0.95"]) == 2

    # Build snapshot with DIR/MM roles, WhaleDeltaEvent, and ERC-20 stablecoin inflow
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    candles = [
        Candle(timestamp_ms=1_700_000_000_000 + i * 3_600_000, open=73.0, high=74.0, low=72.0, close=73.0, volume=100.0)
        for i in range(60)
    ]
    tf_1h = compute_timeframe_indicators("1h", candles)
    mkt = PerpMarketData(
        symbol="SOL", mark_price=73.0, funding_rate_hourly=0.0001, funding_rate_annualized_pct=87.6,
        open_interest_coins=1_000_000.0, open_interest_usd=73_000_000.0, volume_24h_usd=100_000_000.0,
        orderbook=OrderbookSummary(
            best_bid=72.99, best_ask=73.01, mid_price=73.0, spread_bps=2.74,
            bid_notional_top_n=100_000.0, ask_notional_top_n=100_000.0, imbalance_ratio=0.0, levels=5,
        ),
        timeframes={"1h": tf_1h},
    )
    snap = MarketWhaleSnapshot(
        collected_at_utc=now,
        symbols=["SOL"],
        markets={"SOL": mkt},
        whales=[
            WhaleWalletSnapshot(
                wallet="0x010461c14e146ac35fe42271bdc1134ee31c703a",
                label="Growi HF Vault",
                wallet_type="market_maker_vault",
                account_value_usd=5_000_000.0, total_notional_usd=800_000.0, withdrawable_usd=4_000_000.0,
                positions=[
                    WhalePosition(
                        wallet="0x010461c14e146ac35fe42271bdc1134ee31c703a",
                        label="Growi HF Vault", symbol="SOL", side="LONG",
                        size_coins=10958.9, notional_usd=800_000.0, entry_price=76.0, unrealized_pnl_usd=-30_000.0,
                    )
                ],
            ),
            WhaleWalletSnapshot(
                wallet="0x1e37a337ed460039d1b15bd3bc489de789768d5e",
                label="Long HYPE/BTC Vault",
                wallet_type="directional_whale",
                account_value_usd=3_000_000.0, total_notional_usd=400_000.0, withdrawable_usd=2_500_000.0,
                positions=[
                    WhalePosition(
                        wallet="0x1e37a337ed460039d1b15bd3bc489de789768d5e",
                        label="Long HYPE/BTC Vault", symbol="SOL", side="SHORT",
                        size_coins=5479.4, notional_usd=400_000.0, entry_price=87.0, unrealized_pnl_usd=70_000.0,
                    )
                ],
            ),
        ],
        whale_deltas=[
            WhaleDeltaEvent(
                wallet="0x1e37a337ed460039d1b15bd3bc489de789768d5e",
                label="Long HYPE/BTC Vault",
                wallet_type="directional_whale",
                symbol="SOL",
                event_type="INCREASED",
                side="SHORT",
                prev_notional_usd=300_000.0,
                curr_notional_usd=400_000.0,
                delta_notional_usd=100_000.0,
                observed_at_utc=now,
            )
        ],
        onchain_flows=OnChainFlowSummary(
            status="ok",
            monitored_wallets=3,
            events=[
                ExchangeFlowEvent(
                    tx_hash="0xabc", timestamp_utc=now, exchange_label="Binance 14",
                    wallet_address="0x28c6c06298d514db089934071355e5743bf21d60",
                    direction="INFLOW", asset="USDT", amount=150_000.0,
                    from_address="0x1111111111111111111111111111111111111111",
                    to_address="0x28c6c06298d514db089934071355e5743bf21d60",
                )
            ],
            net_inflow_eth=-12.5,
            net_inflow_usd_stablecoins=150_000.0,
        ),
    )

    monkeypatch.setattr("custom.cli.collect_market_whale_snapshot", lambda **kwargs: snap)
    ws_win = {
        "SOL": TickPriceWindow(
            symbol="SOL", last_price=73.0, window_low=72.8, window_high=73.3, tick_count=12, last_update_utc=now
        )
    }
    for width in (80, 140):
        console = Console(width=width, height=55, record=True)
        code = run_once(
            symbols=["SOL"],
            mode="deterministic",
            leverage=3.0,
            db_path=str(tmp_path / f"p2_cli_{width}.db"),
            initial_balance_usd=10_000.0,
            ws_windows=ws_win,
            console=console,
        )
        assert code == 0
        txt = console.export_text()
        assert "MM" in txt and "DIR" in txt
        assert "Whale Deltas:" in txt and "INCREASED" in txt
        assert "Stablecoins (USDT/USDC)" in txt
        assert "Funding Paid/Recvd:" in txt
        assert "WS Live Tick Ranges:" in txt
        assert "$…" not in txt, f"Found '$…' truncation at width={width}"
