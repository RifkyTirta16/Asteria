"""Unit & integration tests for Phase 2B (Regime Strategy, Cooldown, Circuit Breakers, Trailing Stop),
Phase 3 (FinAgent Bridge, MCP Stdio Server, 1-Click Copilot), and Phase 4 Readiness Gate.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from custom.cli import build_arg_parser, run_backtest, run_copilot_cli, run_graduation_check
from custom.data.hyperliquid import (
    classify_market_regime,
    compute_efficiency_ratio,
    compute_timeframe_indicators,
    compute_wilder_adx,
)
from custom.data.schemas import (
    Candle,
    FundingHistoryPoint,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
)
from custom.engine.ai_desk import AITradingDesk
from custom.engine.copilot import (
    LIVE_EXECUTION_HARD_DISABLED,
    PAPER_COPILOT_ONLY,
    CopilotManager,
    build_fincept_prepare_command,
    evaluate_graduation_gate,
)
from custom.engine.models import (
    AccountStats,
    BacktestReport,
    BacktestSplitMetrics,
    ClosedTrade,
    RiskConfig,
    RiskDecision,
    TradeProposal,
)
from custom.engine.paper_trader import PaperTrader
from custom.engine.risk_gate import RiskGate
from custom.integration.finagent_bridge import dispatch_finagent_payload, load_custom_agent_cards
from custom.integration.mcp_server import TOOL_DEFINITIONS, handle_jsonrpc_message

PROJECT_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_candles_from_closes(
    closes: list[float],
    *,
    interval_ms: int = 3_600_000,
    wick: float = 0.8,
    start_ts: int = 1_700_000_000_000,
) -> list[Candle]:
    out: list[Candle] = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        out.append(
            Candle(
                timestamp_ms=start_ts + i * interval_ms,
                open=o,
                high=max(o, c) + wick,
                low=max(0.01, min(o, c) - wick),
                close=c,
                volume=1_000.0,
            )
        )
    return out


def _make_snapshot_from_candles(
    *,
    symbol: str = "BTC",
    candles_4h: list[Candle],
    candles_1h: list[Candle],
    candles_15m: list[Candle],
    funding_hourly: float = 0.00001,
    imbalance_ratio: float = 0.30,
) -> MarketWhaleSnapshot:
    tf_4h = compute_timeframe_indicators("4h", candles_4h)
    tf_1h = compute_timeframe_indicators("1h", candles_1h)
    tf_15m = compute_timeframe_indicators("15m", candles_15m)
    mark = tf_1h.last_close
    ob = OrderbookSummary(
        best_bid=mark * 0.9999,
        best_ask=mark * 1.0001,
        mid_price=mark,
        spread_bps=2.0,
        bid_notional_top_n=500_000.0 * (1.0 + imbalance_ratio),
        ask_notional_top_n=500_000.0 * (1.0 - imbalance_ratio),
        imbalance_ratio=imbalance_ratio,
        levels=10,
    )
    market = PerpMarketData(
        symbol=symbol,
        mark_price=mark,
        oracle_price=mark,
        mid_price=mark,
        funding_rate_hourly=funding_hourly,
        funding_rate_annualized_pct=funding_hourly * 24.0 * 365.0 * 100.0,
        open_interest_coins=1000.0,
        open_interest_usd=1000.0 * mark,
        volume_24h_usd=50_000_000.0,
        prev_day_price=mark * 0.99,
        change_24h_pct=1.0,
        orderbook=ob,
        timeframes={"4h": tf_4h, "1h": tf_1h, "15m": tf_15m},
    )
    return MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        symbols=[symbol],
        markets={symbol: market},
        whales=[],
        onchain_flows=OnChainFlowSummary(
            status="disabled_no_api_key",
            reason="ETHERSCAN_API_KEY not configured",
            monitored_wallets=3,
        ),
    )


def _approved_decision(
    *,
    symbol: str = "BTC",
    side: str = "LONG",
    entry: float = 100.0,
    sl: float = 95.0,
    tp: float = 112.0,
    size: float = 20.0,
    leverage: float = 3.0,
) -> RiskDecision:
    notional = entry * size
    margin = notional / leverage
    stop_dist = abs(entry - sl)
    return RiskDecision(
        approved=True,
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        entry_price=entry,
        stop_loss=sl,
        take_profit=tp,
        rr_ratio=abs(tp - entry) / stop_dist,
        stop_distance_usd=stop_dist,
        stop_distance_pct=stop_dist / entry,
        risk_budget_usd=100.0,
        actual_risk_usd=size * stop_dist,
        actual_risk_pct=0.01,
        position_size_coins=size,
        notional_usd=notional,
        margin_required_usd=margin,
        requested_leverage=leverage,
        effective_leverage=leverage,
        account_leverage=notional / 10_000.0,
        projected_total_exposure_leverage=notional / 10_000.0,
        estimated_liquidation_price=entry * (0.68 if side == "LONG" else 1.32),
        liquidation_buffer_pct=0.84,
    )


def _closed_trade(
    *,
    symbol: str = "BTC",
    side: str = "LONG",
    pnl: float = -100.0,
    reason: str = "STOP_LOSS",
    closed_at: datetime,
) -> ClosedTrade:
    return ClosedTrade(
        trade_id=f"TRD-{symbol}-{int(closed_at.timestamp())}",
        position_id=f"POS-{symbol}-1",
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        size_coins=1.0,
        entry_price=100.0,
        entry_fill_price=100.0,
        exit_price=95.0 if pnl < 0 else 110.0,
        exit_fill_price=95.0 if pnl < 0 else 110.0,
        stop_loss=95.0,
        take_profit=110.0,
        liquidation_price=67.0,
        leverage=3.0,
        entry_notional_usd=100.0,
        exit_notional_usd=95.0,
        margin_locked_usd=33.33,
        entry_fee_usd=0.05,
        exit_fee_usd=0.05,
        total_fee_usd=0.10,
        total_funding_usd=0.0,
        gross_pnl_usd=pnl,
        realized_pnl_usd=pnl,
        return_on_margin_pct=(pnl / 33.33) * 100.0,
        bankruptcy_capped=False,
        close_reason=reason,  # type: ignore[arg-type]
        opened_at_utc=closed_at - timedelta(hours=1),
        closed_at_utc=closed_at,
    )


# ---------------------------------------------------------------------------
# 1. Regime Indicators: Wilder ADX, Efficiency Ratio & Regime Classification
# ---------------------------------------------------------------------------


def test_wilder_adx_efficiency_ratio_and_regime_classification() -> None:
    # Insufficient bars -> None / unknown
    short_candles = _make_candles_from_closes([100.0 + i for i in range(27)])
    assert compute_wilder_adx(short_candles, period=14) == (None, None, None)
    assert compute_efficiency_ratio([100.0 + i for i in range(20)], period=20) is None
    assert classify_market_regime(None, 0.5) == "unknown"

    # Strong monotonic uptrend -> ADX high, +DI > -DI, ER == 1.0, regime == "trending"
    trend_candles = _make_candles_from_closes([100.0 + i * 2.5 for i in range(60)], wick=0.5)
    adx, pdi, mdi = compute_wilder_adx(trend_candles, period=14)
    er = compute_efficiency_ratio([c.close for c in trend_candles], period=20)
    assert adx is not None and pdi is not None and mdi is not None and er is not None
    assert adx >= 50.0
    assert pdi > mdi
    assert er == pytest.approx(1.0)
    assert classify_market_regime(adx, er) == "trending"

    # Flat/sawtooth chop -> low ADX, low ER, regime == "ranging"
    chop_closes = [100.0 + (2.0 if i % 2 == 0 else -2.0) for i in range(60)]
    chop_candles = _make_candles_from_closes(chop_closes, wick=1.0)
    c_adx, _, _ = compute_wilder_adx(chop_candles, period=14)
    c_er = compute_efficiency_ratio(chop_closes, period=20)
    assert c_adx is not None and c_er is not None
    assert c_er == pytest.approx(0.0, abs=0.05)
    assert classify_market_regime(c_adx, c_er) == "ranging"
    assert classify_market_regime(19.5, 0.24) == "volatile_chop"


# ---------------------------------------------------------------------------
# 2. Strategy Profile: Regime Filter Blocks Chop That Baseline Takes
# ---------------------------------------------------------------------------


def test_regime_filtered_blocks_choppy_setup_that_baseline_legacy_takes() -> None:
    # 4h & 1h show slight positive EMA bias, while recent 1h bars are choppy sawtooth
    # (low Efficiency Ratio < 0.20, ranging regime) -> baseline_legacy triggers LONG,
    # whereas regime_filtered blocks it as PASS!
    c_4h = _make_candles_from_closes([100.0 + i * 1.2 for i in range(60)], interval_ms=4 * 3_600_000, wick=0.5)

    # First 35 bars build bullish EMA-20 > EMA-50; last 25 bars oscillate sideways around 142 -> low ER & ranging
    c_1h_closes = [100.0 + i * 1.2 for i in range(35)]
    for j in range(25):
        # End slightly above EMA-20 > EMA-50 while alternating up/down violently
        c_1h_closes.append(142.0 + (2.5 if j % 2 == 0 else -2.0) + (0.08 * j))
    c_1h = _make_candles_from_closes(c_1h_closes, interval_ms=3_600_000, wick=0.8)
    c_15m = _make_candles_from_closes([140.0 + i * 0.2 for i in range(60)], interval_ms=900_000, wick=0.4)

    snap = _make_snapshot_from_candles(
        symbol="SOL",
        candles_4h=c_4h,
        candles_1h=c_1h,
        candles_15m=c_15m,
        imbalance_ratio=0.35,
    )
    tf_1h = snap.markets["SOL"].timeframes["1h"]
    assert tf_1h.trend_bias == "bullish"
    assert tf_1h.regime == "ranging"

    legacy_desk = AITradingDesk(mode="deterministic", strategy_profile="baseline_legacy")
    regime_desk = AITradingDesk(mode="deterministic", strategy_profile="regime_filtered")

    res_legacy = legacy_desk.analyze_symbol(snap, "SOL")
    res_regime = regime_desk.analyze_symbol(snap, "SOL")

    assert res_legacy.analyst_opinion.stance == "LONG"
    assert res_regime.analyst_opinion.stance == "PASS"
    assert res_regime.proposal.side == "PASS"
    assert any("regime" in f.lower() for f in res_regime.analyst_opinion.risk_flags)


# ---------------------------------------------------------------------------
# 3. RiskGate Post-Stop Cooldown & Consecutive-Loss Circuit Breaker
# ---------------------------------------------------------------------------


def test_risk_gate_post_stop_cooldown_and_consecutive_loss_circuit_breaker() -> None:
    now = datetime(2026, 6, 5, 12, 0, 0, tzinfo=timezone.utc)
    proposal_long = TradeProposal(
        symbol="BTC",
        side="LONG",
        entry_price=100.0,
        stop_loss=95.0,
        take_profit=112.0,
        requested_leverage=3.0,
        atr_value=3.0,
    )

    # 1) Cooldown blocks same-(symbol, side) re-entry 2h after STOP_LOSS (< 6h = 360m)
    gate_cd = RiskGate(RiskConfig(cooldown_minutes_after_stop=360))
    recent_sl = _closed_trade(symbol="BTC", side="LONG", pnl=-100.0, reason="STOP_LOSS", closed_at=now - timedelta(hours=2))
    dec_blocked = gate_cd.evaluate(
        proposal=proposal_long,
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        recent_closed_trades=[recent_sl],
        eval_time_utc=now,
    )
    assert dec_blocked.approved is False
    assert any("cooldown" in r.lower() for r in dec_blocked.rejection_reasons)

    # Opposite side (SHORT) is NOT blocked by LONG stop cooldown
    proposal_short = TradeProposal(
        symbol="BTC",
        side="SHORT",
        entry_price=100.0,
        stop_loss=105.0,
        take_profit=88.0,
        requested_leverage=3.0,
        atr_value=3.0,
    )
    dec_opp = gate_cd.evaluate(
        proposal=proposal_short,
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        recent_closed_trades=[recent_sl],
        eval_time_utc=now,
    )
    assert dec_opp.approved is True

    # Once >= 360m elapsed, same-side LONG is allowed again
    older_sl = _closed_trade(symbol="BTC", side="LONG", pnl=-100.0, reason="STOP_LOSS", closed_at=now - timedelta(hours=7))
    dec_expired = gate_cd.evaluate(
        proposal=proposal_long,
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        recent_closed_trades=[older_sl],
        eval_time_utc=now,
    )
    assert dec_expired.approved is True

    # 2) Consecutive-loss circuit breaker triggers kill-switch at streak >= 3
    gate_cb = RiskGate(RiskConfig(cooldown_minutes_after_stop=0, max_consecutive_losses=3))
    losses_3 = [
        _closed_trade(symbol="ETH", side="LONG", pnl=-80.0, reason="STOP_LOSS", closed_at=now - timedelta(hours=10)),
        _closed_trade(symbol="SOL", side="SHORT", pnl=-90.0, reason="STOP_LOSS", closed_at=now - timedelta(hours=8)),
        _closed_trade(symbol="BTC", side="SHORT", pnl=-70.0, reason="STOP_LOSS", closed_at=now - timedelta(hours=4)),
    ]
    dec_cb = gate_cb.evaluate(
        proposal=proposal_long,
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        recent_closed_trades=losses_3,
        eval_time_utc=now,
    )
    assert dec_cb.approved is False
    assert dec_cb.kill_switch_triggered is True
    assert any("consecutive-loss" in r.lower() for r in dec_cb.rejection_reasons)

    # A more recent WIN resets the streak
    with_recent_win = losses_3 + [
        _closed_trade(symbol="SOL", side="LONG", pnl=200.0, reason="TAKE_PROFIT", closed_at=now - timedelta(hours=1)),
    ]
    dec_reset = gate_cb.evaluate(
        proposal=proposal_long,
        equity_usd=10_000.0,
        daily_start_equity_usd=10_000.0,
        open_positions=[],
        recent_closed_trades=with_recent_win,
        eval_time_utc=now,
    )
    assert dec_reset.approved is True
    assert dec_reset.kill_switch_triggered is False


# ---------------------------------------------------------------------------
# 4. PaperTrader Trailing Stop Ratchet (Zero Same-Bar Lookahead)
# ---------------------------------------------------------------------------


def test_trailing_stop_ratchets_post_bar_only_with_zero_same_bar_lookahead() -> None:
    # Entry=100, SL=95 (init_dist=5), TP=125 (5R target so trailing kicks in before TP)
    with PaperTrader(db_path=":memory:", slippage_bps=0.0, taker_fee_bps=0.0) as trader:
        pos = trader.open_position(
            _approved_decision(symbol="SOL", side="LONG", entry=100.0, sl=95.0, tp=125.0, size=10.0)
        )
        assert pos.initial_stop_distance_usd == pytest.approx(5.0)
        assert pos.trailing_active is False

        # Bar 1: closes at +1.6R (108.0), stays above old SL (95.0) -> ratchets to breakeven+15bps (100.15)
        closed1 = trader.update_mark_to_market(
            {"SOL": 108.0},
            price_ranges={"SOL": (96.0, 109.0)},
            enable_trailing_stop=True,
        )
        assert closed1 == []
        p1 = trader.get_open_positions()[0]
        assert p1.trailing_active is True
        assert p1.stop_loss == pytest.approx(100.15)

        # Bar 2: wild bar whose low dips to 99.5 (below new SL 100.15) AND close rockets to 115.0:
        # Must trigger STOP_LOSS at 100.15 FIRST (no same-bar trailing lookahead!)
        closed2 = trader.update_mark_to_market(
            {"SOL": 115.0},
            price_ranges={"SOL": (99.5, 116.0)},
            enable_trailing_stop=True,
        )
        assert len(closed2) == 1
        assert closed2[0].close_reason == "STOP_LOSS"
        assert closed2[0].exit_price == pytest.approx(100.15)
        assert closed2[0].realized_pnl_usd > 0.0  # Breakeven+buffer locked in a small gain!

    # Second trade testing >= 2.0R trail follow-through
    with PaperTrader(db_path=":memory:", slippage_bps=0.0, taker_fee_bps=0.0) as trader2:
        trader2.open_position(
            _approved_decision(symbol="ETH", side="LONG", entry=100.0, sl=95.0, tp=125.0, size=10.0)
        )
        # Move to 112.0 (+2.4R >= 2.0R) -> SL trails at 112.0 - 1.5 * 5.0 = 104.5
        closed = trader2.update_mark_to_market(
            {"ETH": 112.0},
            price_ranges={"ETH": (99.0, 112.5)},
            enable_trailing_stop=True,
        )
        assert closed == []
        p2 = trader2.get_open_positions()[0]
        assert p2.trailing_active is True
        assert p2.stop_loss == pytest.approx(104.5)


# ---------------------------------------------------------------------------
# 5. Phase 3: 1-Click Copilot Ticket Lifecycle & Hard Live-Execution Block
# ---------------------------------------------------------------------------


def test_copilot_ticket_lifecycle_security_drift_ttl_and_hard_live_block() -> None:
    assert PAPER_COPILOT_ONLY is True
    assert LIVE_EXECUTION_HARD_DISABLED is True

    cmd = build_fincept_prepare_command("BTC", "LONG", 0.05, 60000.0, 58800.0, 63360.0, 3.0)
    assert "place_order.py hyperliquid BTC/USDC:USDC buy limit" in cmd
    assert "--prepare-only" in cmd

    c_4h = _make_candles_from_closes([50_000.0 + i * 150.0 for i in range(60)], interval_ms=4 * 3_600_000, wick=250.0)
    c_1h = _make_candles_from_closes([50_000.0 + i * 150.0 for i in range(60)], interval_ms=3_600_000, wick=250.0)
    c_15m = _make_candles_from_closes([55_000.0 + i * 50.0 for i in range(60)], interval_ms=900_000, wick=100.0)
    snap = _make_snapshot_from_candles(symbol="BTC", candles_4h=c_4h, candles_1h=c_1h, candles_15m=c_15m)
    mark = snap.markets["BTC"].mark_price

    t0 = datetime(2026, 6, 5, 10, 0, 0, tzinfo=timezone.utc)
    risk_cfg = RiskConfig()
    desk = AITradingDesk(mode="deterministic", risk_config=risk_cfg, strategy_profile="regime_filtered")
    gate = RiskGate(config=risk_cfg)

    with PaperTrader(db_path=":memory:") as trader:
        mgr = CopilotManager(paper_trader=trader, risk_gate=gate, desk=desk, ttl_seconds=300, max_entry_drift_bps=30.0)

        ticket = mgr.prepare_ticket(snap, "BTC", requested_leverage=3.0, now_utc=t0)
        assert ticket.status == "PENDING_CONFIRMATION"
        assert ticket.side == "LONG"
        assert ticket.fincept_prepare_cli_preview is not None
        assert "--prepare-only" in ticket.fincept_prepare_cli_preview

        # 1) Hard Fase 4 block on execution_target != "paper"
        with pytest.raises(PermissionError, match="LIVE_EXECUTION_BLOCKED"):
            mgr.confirm_ticket(ticket.ticket_id, ticket.confirm_token, mark, execution_target="live", now_utc=t0 + timedelta(seconds=10))

        # 2) Invalid confirm_token rejected
        with pytest.raises(ValueError, match="Invalid confirm_token"):
            mgr.confirm_ticket(ticket.ticket_id, "WRONGTOK", mark, now_utc=t0 + timedelta(seconds=10))

        # 3) Price drift > 30 bps rejected
        with pytest.raises(ValueError, match="drifted"):
            mgr.confirm_ticket(ticket.ticket_id, ticket.confirm_token, mark * 1.01, now_utc=t0 + timedelta(seconds=10))

        # 4) Valid confirm opens paper position cleanly
        confirmed, pos = mgr.confirm_ticket(
            ticket.ticket_id,
            ticket.confirm_token,
            mark * 1.001,  # 10 bps <= 30 bps
            execution_target="paper",
            now_utc=t0 + timedelta(seconds=30),
        )
        assert confirmed.status == "CONFIRMED_PAPER"
        assert pos is not None
        assert confirmed.paper_position_id == pos.position_id
        assert len(trader.get_open_positions()) == 1

        # 5) Expired TTL test + cancel test on fresh non-correlated HYPE tickets
        snap_hype = _make_snapshot_from_candles(
            symbol="HYPE",
            candles_4h=_make_candles_from_closes([15.0 + i * 0.08 for i in range(60)], interval_ms=4 * 3_600_000, wick=0.12),
            candles_1h=_make_candles_from_closes([15.0 + i * 0.08 for i in range(60)], interval_ms=3_600_000, wick=0.12),
            candles_15m=_make_candles_from_closes([18.0 + i * 0.03 for i in range(60)], interval_ms=900_000, wick=0.05),
        )
        hype_mark = snap_hype.markets["HYPE"].mark_price
        t_exp = mgr.prepare_ticket(snap_hype, "HYPE", requested_leverage=3.0, now_utc=t0)
        assert t_exp.status == "PENDING_CONFIRMATION"
        with pytest.raises(ValueError, match="expired"):
            mgr.confirm_ticket(t_exp.ticket_id, t_exp.confirm_token, hype_mark, now_utc=t0 + timedelta(seconds=301))

        listed = mgr.list_tickets(limit=10)
        by_id = {x.ticket_id: x for x in listed}
        assert by_id[t_exp.ticket_id].status == "EXPIRED"

        t_cancel = mgr.prepare_ticket(snap_hype, "HYPE", requested_leverage=3.0, now_utc=t0)
        cancelled = mgr.cancel_ticket(t_cancel.ticket_id, now_utc=t0 + timedelta(seconds=5))
        assert cancelled.status == "CANCELLED"


# ---------------------------------------------------------------------------
# 6. Phase 3 Integrations: FinAgent Bridge & MCP Stdio Server
# ---------------------------------------------------------------------------


def test_finagent_bridge_discover_stream_and_env_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cards = load_custom_agent_cards()
    assert len(cards) == 2
    assert {c["id"] for c in cards} == {"crypto_futures_analyst", "bear_skeptic_agent"}

    c_4h = _make_candles_from_closes([50_000.0 + i * 150.0 for i in range(60)], interval_ms=4 * 3_600_000, wick=250.0)
    c_1h = _make_candles_from_closes([50_000.0 + i * 150.0 for i in range(60)], interval_ms=3_600_000, wick=250.0)
    c_15m = _make_candles_from_closes([55_000.0 + i * 50.0 for i in range(60)], interval_ms=900_000, wick=100.0)
    snap = _make_snapshot_from_candles(symbol="BTC", candles_4h=c_4h, candles_1h=c_1h, candles_15m=c_15m)

    monkeypatch.delenv("TEST_FINAGENT_SECRET", raising=False)
    res = dispatch_finagent_payload(
        {
            "action": "run",
            "api_keys": {"TEST_FINAGENT_SECRET": "temp-secret-123"},
            "params": {
                "symbol": "BTC",
                "mode": "deterministic",
                "snapshot": snap.to_json_dict(),
                "db_path": str(tmp_path / "bridge.db"),
            },
            "config": {},
        }
    )
    assert res["success"] is True
    assert res["paper_trading_only"] is True
    assert "BTC" in res["debates"]
    assert os.environ.get("TEST_FINAGENT_SECRET") is None  # Cleanly restored

    # Subprocess --stdin --stream protocol check matching finagent_core/main.py
    proc = subprocess.run(
        [sys.executable, "-m", "custom.integration.finagent_bridge", "--stdin", "--stream"],
        input=json.dumps({"action": "discover", "api_keys": {}, "params": {}, "config": {}}),
        text=True,
        capture_output=True,
        cwd=str(PROJECT_ROOT),
        check=False,
    )
    assert proc.returncode == 0
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert any(ln.startswith("THINKING:") for ln in lines)
    assert any(ln.startswith("TOKEN:") for ln in lines)
    assert any(ln == "DONE: completed" for ln in lines)
    final_json = json.loads(lines[-1])
    assert final_json["success"] is True
    assert len(final_json["agents"]) == 2


def test_mcp_server_jsonrpc_protocol_and_tools(tmp_path: Path) -> None:
    init_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["protocolVersion"] == "2024-11-05"

    # Notification MUST return None (no stdout response)
    assert handle_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    ping_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}

    list_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
    assert list_resp is not None
    tools = list_resp["result"]["tools"]
    assert len(tools) == len(TOOL_DEFINITIONS) == 5
    assert {t["name"] for t in tools} == {
        "futures_market_whale_snapshot",
        "futures_ai_debate",
        "futures_backtest_walk_forward",
        "futures_paper_portfolio",
        "futures_copilot_ticket",
    }

    db_file = str(tmp_path / "mcp_paper.db")
    call_port = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "futures_paper_portfolio", "arguments": {"db_path": db_file}},
        }
    )
    assert call_port is not None
    assert call_port["result"]["isError"] is False
    assert call_port["result"]["structuredContent"]["paper_trading_only"] is True
    assert call_port["result"]["structuredContent"]["live_execution_hard_disabled"] is True

    call_tkt = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "futures_copilot_ticket",
                "arguments": {"operation": "list", "db_path": db_file},
            },
        }
    )
    assert call_tkt is not None
    assert call_tkt["result"]["isError"] is False
    assert call_tkt["result"]["structuredContent"]["tickets"] == []

    # Live execution block via MCP tool
    call_live_block = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "futures_copilot_ticket",
                "arguments": {
                    "operation": "confirm",
                    "ticket_id": "TKT-BTC-1",
                    "confirm_token": "ABC12345",
                    "execution_target": "live",
                    "db_path": db_file,
                },
            },
        }
    )
    assert call_live_block is not None
    assert call_live_block["result"]["isError"] is True
    assert "LIVE_EXECUTION_BLOCKED" in call_live_block["result"]["content"][0]["text"]

    # Unknown method -> -32601
    unk = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 7, "method": "foo/bar", "params": {}})
    assert unk is not None
    assert unk["error"]["code"] == -32601


# ---------------------------------------------------------------------------
# 7. Phase 4 Graduation Gate & CLI 80/140-col Tests
# ---------------------------------------------------------------------------


def _sample_report(*, oos_trades: int, oos_pf: float, oos_exp: float, oos_ret: float, oos_dd: float) -> BacktestReport:
    now = datetime(2026, 6, 10, 0, 0, 0, tzinfo=timezone.utc)
    split = BacktestSplitMetrics(
        window_name="in_sample",
        start_utc=now - timedelta(days=30),
        end_utc=now - timedelta(days=12),
        bars_evaluated=200,
        total_trades=20,
        wins=10,
        losses=10,
        win_rate_pct=50.0,
        profit_factor=1.3,
        profit_factor_note="computed",
        expectancy_usd=25.0,
        net_return_pct=5.0,
        max_drawdown_pct=6.0,
        buy_and_hold_return_pct=2.0,
        excess_return_vs_bh_pct=3.0,
    )
    oos = BacktestSplitMetrics(
        window_name="out_of_sample",
        start_utc=now - timedelta(days=12),
        end_utc=now,
        bars_evaluated=150,
        total_trades=oos_trades,
        wins=max(1, oos_trades // 2),
        losses=max(1, oos_trades - oos_trades // 2),
        win_rate_pct=50.0,
        profit_factor=oos_pf,
        profit_factor_note="computed",
        expectancy_usd=oos_exp,
        net_return_pct=oos_ret,
        max_drawdown_pct=oos_dd,
        buy_and_hold_return_pct=-4.0,
        excess_return_vs_bh_pct=oos_ret + 4.0,
    )
    return BacktestReport(
        symbols=["BTC", "ETH", "SOL"],
        days=45,
        train_ratio=0.6,
        strategy_profile="regime_filtered",
        trailing_stop_enabled=True,
        initial_balance_usd=10_000.0,
        final_equity_usd=10_000.0 * (1.0 + oos_ret / 100.0),
        overall=split.model_copy(update={"window_name": "overall"}),
        in_sample=split,
        out_of_sample=oos,
    )


def test_graduation_gate_pass_and_fail_scenarios() -> None:
    passing_report = _sample_report(oos_trades=20, oos_pf=1.45, oos_exp=35.0, oos_ret=7.0, oos_dd=6.5)
    clean_stats = AccountStats(
        initial_balance_usd=10_000.0,
        current_equity_usd=10_200.0,
        cash_balance_usd=10_200.0,
        margin_locked_usd=0.0,
        unrealized_pnl_usd=0.0,
        net_realized_pnl_usd=200.0,
        gross_profit_usd=400.0,
        gross_loss_usd=200.0,
        total_fees_usd=15.0,
        total_funding_usd=-2.0,
        return_pct=2.0,
        daily_start_equity_usd=10_200.0,
        daily_drawdown_pct=0.0,
        max_drawdown_pct=2.0,
        total_trades=4,
        wins=2,
        losses=2,
        breakeven=0,
        open_positions_count=0,
        win_rate_pct=50.0,
        profit_factor=2.0,
        profit_factor_note="computed",
    )
    gate_pass = evaluate_graduation_gate(passing_report, clean_stats)
    assert gate_pass.ready_for_copilot_paper is True
    assert gate_pass.ready_for_controlled_auto is True
    assert gate_pass.live_execution_unlocked is False
    assert all(c.passed for c in gate_pass.checks)

    failing_report = _sample_report(oos_trades=8, oos_pf=0.75, oos_exp=-40.0, oos_ret=-3.2, oos_dd=15.0)
    gate_fail = evaluate_graduation_gate(failing_report, clean_stats)
    assert gate_fail.ready_for_copilot_paper is True
    assert gate_fail.ready_for_controlled_auto is False
    assert gate_fail.live_execution_unlocked is False
    assert sum(1 for c in gate_fail.checks if not c.passed) == 5


def test_cli_compare_graduation_and_copilot_rendering_80_and_140_cols(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    parser = build_arg_parser()
    parsed = parser.parse_args(["--backtest", "--strategy", "compare", "--days", "45", "--no-trailing-stop"])
    assert parsed.strategy == "compare"
    assert parsed.trailing_stop is False
    assert parsed.days == 45

    # Build small synthetic multi-symbol dataset for offline compare & graduation CLI test
    hour_ms = 3_600_000
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % (4 * hour_ms))
    c_1h = _make_candles_from_closes([100.0 + i * 0.5 for i in range(95)], interval_ms=hour_ms, start_ts=t0, wick=0.8)
    c_4h = []
    for k in range(60, 0, -1):
        b = 70.0 + (60 - k) * 0.5
        c_4h.append(Candle(timestamp_ms=t0 - k * 4 * hour_ms, open=b, high=b + 1.0, low=b - 1.0, close=b + 0.5, volume=4000.0))
    for idx in range(0, len(c_1h) - 3, 4):
        chunk = c_1h[idx : idx + 4]
        c_4h.append(
            Candle(
                timestamp_ms=chunk[0].timestamp_ms,
                open=chunk[0].open,
                high=max(x.high for x in chunk),
                low=min(x.low for x in chunk),
                close=chunk[-1].close,
                volume=sum(x.volume for x in chunk),
            )
        )
    c_15m = []
    for c in c_1h:
        for q in range(4):
            px = c.open + (c.close - c.open) * ((q + 1) / 4.0)
            c_15m.append(Candle(timestamp_ms=c.timestamp_ms + q * 900_000, open=px, high=px + 0.3, low=px - 0.3, close=px, volume=250.0))
    funding = [FundingHistoryPoint(symbol="SOL", timestamp_ms=c.timestamp_ms, funding_rate_hourly=0.00005) for c in c_1h]
    dataset = {"SOL": {"candles": {"15m": c_15m, "1h": c_1h, "4h": c_4h}, "funding": funding}}

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", lambda **kwargs: dataset)
    db_file = str(tmp_path / "cli_phase3.db")

    for width in (80, 140):
        c1 = Console(width=width, height=50, record=True)
        assert (
            run_backtest(
                symbols=["SOL"],
                days=14,
                train_ratio=0.6,
                leverage=3.0,
                initial_balance_usd=10_000.0,
                strategy="compare",
                as_json=False,
                console=c1,
            )
            == 0
        )
        out1 = c1.export_text()
        assert "STRATEGY COMPARISON" in out1
        assert "$…" not in out1

        c2 = Console(width=width, height=50, record=True)
        assert (
            run_graduation_check(
                symbols=["SOL"],
                days=14,
                train_ratio=0.6,
                leverage=3.0,
                initial_balance_usd=10_000.0,
                db_path=db_file,
                as_json=False,
                console=c2,
            )
            == 0
        )
        out2 = c2.export_text()
        assert "FASE 4 GRADUATION GATE" in out2
        assert "LIVE EXECUTION HARD-DISABLED" in out2
        assert "$…" not in out2

    # CLI Copilot prepare -> list -> confirm
    snap = _make_snapshot_from_candles(
        symbol="SOL",
        candles_4h=c_4h,
        candles_1h=c_1h,
        candles_15m=c_15m,
    )
    monkeypatch.setattr("custom.cli.collect_market_whale_snapshot", lambda **kwargs: snap)

    c_prep = Console(width=80, height=40, record=True)
    assert (
        run_copilot_cli(
            symbols=["SOL"],
            mode="deterministic",
            strategy_profile="regime_filtered",
            leverage=3.0,
            llm_timeout=None,
            db_path=db_file,
            initial_balance_usd=10_000.0,
            prepare_symbol="SOL",
            console=c_prep,
        )
        == 0
    )
    prep_txt = c_prep.export_text()
    assert "TKT-SOL-" in prep_txt
    assert "PENDING_CONFIRMATION" in prep_txt

    with PaperTrader(db_path=db_file) as pt:
        from custom.engine.copilot import CopilotManager as _CM

        tkt = _CM(pt, RiskGate(), AITradingDesk(mode="deterministic")).list_tickets()[0]

    c_conf = Console(width=80, height=40, record=True)
    assert (
        run_copilot_cli(
            symbols=["SOL"],
            mode="deterministic",
            strategy_profile="regime_filtered",
            leverage=3.0,
            llm_timeout=None,
            db_path=db_file,
            initial_balance_usd=10_000.0,
            confirm_ticket_id=tkt.ticket_id,
            confirm_token=tkt.confirm_token,
            console=c_conf,
        )
        == 0
    )
    conf_txt = c_conf.export_text()
    assert "CONFIRMED_PAPER" in conf_txt
    assert "PAPER-SOL-" in conf_txt
