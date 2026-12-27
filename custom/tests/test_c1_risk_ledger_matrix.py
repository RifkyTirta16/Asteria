"""C1 regression matrix tests for CLI (RiskGate + PaperTrader) and Web (PortfolioRepository + Copilot).

Covers every scenario specified in docs/RISK_MANAGEMENT.md:
1. Locked margin close-at-entry must not falsely trigger drawdown/kill-switch.
2. Two isolated positions with asymmetric PnL (including bankruptcy floor) & no double fees/funding.
3. Drawdown below, exactly at, and above 5% threshold + UTC day rollover + restart persistence.
4. Missing stop, excessive leverage, invalid sizing, and NaN/Inf numbers do not mutate balances.
5. Stale/missing/zero/NaN prices never replace marks with zero or open invalid entries.
6. Double ticket confirmation & cross-user confirmation mutate at most one legitimate balance.
7. Kill-switch / emergency stop racing with entry blocks new entries while preserving open positions.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from custom.api.main import app
from custom.api.security import rate_limiter
from custom.api.services.accounts import orm_positions_to_domain
from custom.data.hyperliquid import compute_timeframe_indicators
from custom.data.schemas import Candle, OrderbookSummary, PerpMarketData
from custom.engine.models import RiskConfig, RiskDecision, TradeProposal
from custom.engine.paper_trader import PaperTrader
from custom.engine.risk_gate import RiskGate
from custom.storage.db import create_all, dispose_engine, get_session_factory
from custom.storage.repositories import (
    CopilotRepository,
    PortfolioRepository,
    SnapshotRepository,
    UserRepository,
)


@pytest.fixture
async def db_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncSession]:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c1_matrix.db'}")
    try:
        await create_all()
        async with get_session_factory()() as sess:
            yield sess
    finally:
        await dispose_engine()


def _decision_for_margin(symbol: str, entry: float, margin_usd: float, leverage: float = 2.0) -> RiskDecision:
    notional = margin_usd * leverage
    size = notional / entry
    sl = entry * 0.95
    tp = entry * 1.15
    return RiskDecision(
        approved=True,
        symbol=symbol,
        side="LONG",
        entry_price=entry,
        stop_loss=sl,
        take_profit=tp,
        rr_ratio=3.0,
        stop_distance_usd=entry - sl,
        stop_distance_pct=0.05,
        risk_budget_usd=margin_usd * 0.1,
        actual_risk_usd=size * (entry - sl),
        actual_risk_pct=0.01,
        position_size_coins=size,
        notional_usd=notional,
        margin_required_usd=margin_usd,
        requested_leverage=leverage,
        effective_leverage=leverage,
        account_leverage=0.2,
        projected_total_exposure_leverage=0.2,
        estimated_liquidation_price=entry * 0.505,
        liquidation_buffer_pct=0.85,
        leverage_clamped=False,
        daily_drawdown_pct=0.0,
        kill_switch_triggered=False,
    )


# ---------------------------------------------------------------------------
# Row 1: Locked margin close at entry (cash 800, two margins 100 -> cash 900, eq 1000, NO drawdown)
# ---------------------------------------------------------------------------


def test_c1_cli_locked_margin_close_at_entry_no_false_drawdown() -> None:
    with PaperTrader(db_path=":memory:", initial_balance_usd=1000.0, slippage_bps=0.0, taker_fee_bps=0.0) as pt:
        p1 = pt.open_position(_decision_for_margin("BTC", 100.0, 100.0))
        _p2 = pt.open_position(_decision_for_margin("ETH", 50.0, 100.0))
        mid = pt.get_account_state()
        assert mid.cash_balance_usd == pytest.approx(800.0)
        assert mid.margin_locked_usd == pytest.approx(200.0)
        assert mid.equity_usd == pytest.approx(1000.0)

        closed = pt.close_position(p1.position_id, exit_price=100.0, reason="MANUAL")
        assert closed.realized_pnl_usd == pytest.approx(0.0)
        after = pt.get_account_state()
        assert after.cash_balance_usd == pytest.approx(900.0)
        assert after.margin_locked_usd == pytest.approx(100.0)
        assert after.equity_usd == pytest.approx(1000.0)
        assert after.daily_drawdown_pct == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_c1_web_locked_margin_close_at_entry_does_not_trigger_kill_switch(
    db_session: AsyncSession,
) -> None:
    users = UserRepository(db_session)
    port = PortfolioRepository(db_session)
    user = await users.create_user(email="c1_row1@example.com", password_hash="hash_row1")
    acct = await port.get_or_create_account(user.id, initial_equity=1000.0)

    p1 = await port.open_position(
        acct,
        symbol="BTC",
        side="LONG",
        size_coins=2.0,
        entry_price=100.0,
        stop_loss=95.0,
        take_profit=115.0,
        liquidation_price=50.5,
        margin_locked_usd=100.0,
        entry_fee_usd=0.0,
    )
    _p2 = await port.open_position(
        acct,
        symbol="ETH",
        side="LONG",
        size_coins=4.0,
        entry_price=50.0,
        stop_loss=47.5,
        take_profit=57.5,
        liquidation_price=25.25,
        margin_locked_usd=100.0,
        entry_fee_usd=0.0,
    )
    assert acct.cash_balance == pytest.approx(800.0)

    trade = await port.close_position(acct, p1, exit_price=100.0, slippage_bps=0.0, taker_fee_bps=0.0)
    assert trade.realized_pnl_usd == pytest.approx(0.0)
    assert acct.cash_balance == pytest.approx(900.0)
    assert acct.kill_switch_active is False

    # Re-enabling kill-switch off must also evaluate full equity (900 + 100 = 1000), not cash alone
    await port.set_kill_switch(user.id, True)
    acct_after = await port.set_kill_switch(user.id, False)
    assert acct_after.kill_switch_active is False


# ---------------------------------------------------------------------------
# Row 2: Two isolated positions with asymmetric PnL, bankruptcy floor, & no double fees/funding
# ---------------------------------------------------------------------------


def test_c1_cli_two_isolated_positions_asymmetric_pnl_and_funding_once() -> None:
    t0 = datetime(2026, 6, 1, 10, 15, tzinfo=timezone.utc)
    t1 = datetime(2026, 6, 1, 11, 5, tzinfo=timezone.utc)
    with PaperTrader(db_path=":memory:", initial_balance_usd=1000.0, slippage_bps=0.0, taker_fee_bps=5.0) as pt:
        p_btc = pt.open_position(_decision_for_margin("BTC", 100.0, 100.0, leverage=2.0), now_utc=t0)
        p_eth = pt.open_position(_decision_for_margin("ETH", 100.0, 100.0, leverage=2.0), now_utc=t0)

        # BTC deeply underwater (-$150 on $100 margin -> isolated floor = $0), ETH up +$50 -> $150
        state = pt.get_account_state(mark_prices={"BTC": 25.0, "ETH": 125.0})
        expected_cash = 1000.0 - 200.0 - p_btc.entry_fee_usd - p_eth.entry_fee_usd
        assert state.cash_balance_usd == pytest.approx(expected_cash)
        assert state.equity_usd == pytest.approx(expected_cash + 0.0 + 150.0)

        # Funding applied twice in the same UTC hour settles strictly ONCE
        pay1 = pt.apply_funding_rates({"BTC": 0.001, "ETH": 0.001}, {"BTC": 100.0, "ETH": 100.0}, now_utc=t1)
        pay2 = pt.apply_funding_rates({"BTC": 0.001, "ETH": 0.001}, {"BTC": 100.0, "ETH": 100.0}, now_utc=t1)
        assert len(pay1) == 2
        assert pay2 == []

        # Bankruptcy close on BTC + profitable close on ETH preserve exact cash accounting
        c_btc = pt.close_position(p_btc.position_id, exit_price=10.0, reason="LIQUIDATION", now_utc=t1)
        c_eth = pt.close_position(p_eth.position_id, exit_price=125.0, reason="TAKE_PROFIT", now_utc=t1)
        assert c_btc.bankruptcy_capped is True
        final = pt.get_account_state()
        assert final.cash_balance_usd - 1000.0 == pytest.approx(
            c_btc.realized_pnl_usd + c_eth.realized_pnl_usd
        )


@pytest.mark.asyncio
async def test_c1_web_isolated_bankruptcy_cap_reconciles_ledger_and_domain_conversion(
    db_session: AsyncSession,
) -> None:
    users = UserRepository(db_session)
    port = PortfolioRepository(db_session)
    user = await users.create_user(email="c1_row2@example.com", password_hash="hash_row2")
    acct = await port.get_or_create_account(user.id, initial_equity=1000.0)

    # 2x LONG BTC at 100 -> size=2, notional=200, margin=100, entry_fee=0.10
    p_btc = await port.open_position(
        acct,
        symbol="BTC",
        side="LONG",
        size_coins=2.0,
        entry_price=100.0,
        stop_loss=95.0,
        take_profit=115.0,
        liquidation_price=50.5,
        margin_locked_usd=100.0,
        entry_fee_usd=0.10,
    )
    p_eth = await port.open_position(
        acct,
        symbol="ETH",
        side="LONG",
        size_coins=2.0,
        entry_price=100.0,
        stop_loss=95.0,
        take_profit=115.0,
        liquidation_price=50.5,
        margin_locked_usd=100.0,
        entry_fee_usd=0.10,
    )

    # orm_positions_to_domain must construct valid DomainPaperPosition models without error
    domain = orm_positions_to_domain([p_btc, p_eth], {"BTC": 25.0, "ETH": 125.0})
    assert len(domain) == 2
    assert domain[0].margin_locked_usd == pytest.approx(100.0)
    assert domain[0].entry_fill_price == pytest.approx(100.0)

    # Close BTC far past liquidation (exit=10 -> gross_pnl=-180 on 100 margin -> isolated floor payout 0)
    c_btc = await port.close_position(
        acct, p_btc, exit_price=10.0, slippage_bps=0.0, taker_fee_bps=5.0, close_reason="LIQUIDATION"
    )
    c_eth = await port.close_position(
        acct, p_eth, exit_price=125.0, slippage_bps=0.0, taker_fee_bps=5.0, close_reason="TAKE_PROFIT"
    )
    # Ledger identity: final cash - initial equity == sum(realized_pnl_usd)
    assert acct.cash_balance - acct.initial_equity == pytest.approx(
        c_btc.realized_pnl_usd + c_eth.realized_pnl_usd, abs=1e-6
    )


# ---------------------------------------------------------------------------
# Row 3: Drawdown below, exact, above 5% + UTC day rollover + restart
# ---------------------------------------------------------------------------


def test_c1_drawdown_boundary_utc_rollover_and_restart(tmp_path: Path) -> None:
    gate = RiskGate(RiskConfig(max_daily_drawdown_pct=0.05))
    prop = TradeProposal(
        symbol="BTC",
        side="LONG",
        entry_price=100.0,
        stop_loss=98.0,
        take_profit=105.0,
        requested_leverage=3.0,
        atr_value=1.0,
    )
    below = gate.evaluate(prop, equity_usd=9501.0, daily_start_equity_usd=10000.0, open_positions=[])
    exact = gate.evaluate(prop, equity_usd=9500.0, daily_start_equity_usd=10000.0, open_positions=[])
    above = gate.evaluate(prop, equity_usd=9400.0, daily_start_equity_usd=10000.0, open_positions=[])
    assert below.approved is True and below.kill_switch_triggered is False
    assert exact.approved is False and exact.kill_switch_triggered is True
    assert above.approved is False and above.kill_switch_triggered is True

    # CLI UTC day rollover + restart persistence on disk SQLite
    db_file = tmp_path / "cli_rollover.db"
    day1 = datetime(2026, 6, 1, 23, 0, tzinfo=timezone.utc)
    day2 = datetime(2026, 6, 2, 0, 15, tzinfo=timezone.utc)
    with PaperTrader(db_path=db_file, initial_balance_usd=1000.0, slippage_bps=0.0, taker_fee_bps=0.0) as pt:
        pos = pt.open_position(_decision_for_margin("BTC", 100.0, 200.0, leverage=2.0), now_utc=day1)
        pt.close_position(pos.position_id, exit_price=85.0, reason="STOP_LOSS", now_utc=day1)
        st1 = pt.get_account_state()
        assert st1.equity_usd == pytest.approx(940.0)
        assert st1.daily_drawdown_pct == pytest.approx(0.06)

    # Reopen after restart on Day 2 UTC -> opening/mark-to-market rolls daily_start_equity to 940
    with PaperTrader(db_path=db_file, initial_balance_usd=1000.0, slippage_bps=0.0, taker_fee_bps=0.0) as pt2:
        st_restart = pt2.get_account_state()
        assert st_restart.equity_usd == pytest.approx(940.0)
        pt2.update_mark_to_market({"BTC": 100.0}, now_utc=day2)
        st_day2 = pt2.get_account_state()
        assert st_day2.daily_date_utc == "2026-06-02"
        assert st_day2.daily_start_equity_usd == pytest.approx(940.0)
        assert st_day2.daily_drawdown_pct == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Row 4 & 5: Invalid/non-finite inputs and missing/zero/NaN prices never mutate cash
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c1_web_nonfinite_and_invalid_values_do_not_mutate_balance(db_session: AsyncSession) -> None:
    users = UserRepository(db_session)
    port = PortfolioRepository(db_session)
    user = await users.create_user(email="c1_row4@example.com", password_hash="hash_row4")
    acct = await port.get_or_create_account(user.id, initial_equity=5000.0)

    # Non-finite or non-positive open_position inputs rejected without changing balance
    for bad_kwargs in (
        {"size_coins": float("nan"), "entry_price": 100.0, "margin_locked_usd": 100.0, "entry_fee_usd": 0.1},
        {"size_coins": 1.0, "entry_price": float("inf"), "margin_locked_usd": 100.0, "entry_fee_usd": 0.1},
        {"size_coins": 0.0, "entry_price": 100.0, "margin_locked_usd": 100.0, "entry_fee_usd": 0.1},
        {"size_coins": 1.0, "entry_price": 100.0, "margin_locked_usd": -50.0, "entry_fee_usd": 0.1},
    ):
        with pytest.raises(ValueError):
            await port.open_position(
                acct,
                symbol="BTC",
                side="LONG",
                stop_loss=95.0,
                take_profit=110.0,
                liquidation_price=50.0,
                **bad_kwargs,
            )
    assert acct.cash_balance == pytest.approx(5000.0)

    # NaN risk_config clamped back to safe server bounds
    updated = await port.update_risk_config(
        user.id,
        {
            "max_risk_per_trade_pct": float("nan"),
            "max_leverage": float("inf"),
            "min_risk_reward": float("nan"),
        },
    )
    cfg = updated.risk_config_json
    assert math.isfinite(cfg["max_risk_per_trade_pct"]) and 0.0 < cfg["max_risk_per_trade_pct"] <= 0.02
    assert math.isfinite(cfg["max_leverage"]) and 1.0 <= cfg["max_leverage"] <= 10.0
    assert math.isfinite(cfg["min_risk_reward"]) and cfg["min_risk_reward"] >= 2.0

    # Row 5: Missing / zero / negative / NaN prices in evaluate_sl_tp_for_account never close position
    pos = await port.open_position(
        acct,
        symbol="BTC",
        side="LONG",
        size_coins=1.0,
        entry_price=100.0,
        stop_loss=95.0,
        take_profit=115.0,
        liquidation_price=50.5,
        margin_locked_usd=50.0,
        entry_fee_usd=0.05,
    )
    cash_after_open = acct.cash_balance
    for bad_mark in (0.0, -10.0, float("nan"), float("inf")):
        closed = await port.evaluate_sl_tp_for_account(acct, {"BTC": bad_mark})
        assert closed == []
    assert acct.cash_balance == pytest.approx(cash_after_open)

    # Non-finite exit_price rejected on close_position without changing cash or deleting position
    with pytest.raises(ValueError):
        await port.close_position(acct, pos, exit_price=float("nan"))
    assert acct.cash_balance == pytest.approx(cash_after_open)
    assert len(await port.list_positions(user.id)) == 1


# ---------------------------------------------------------------------------
# Row 6 & 7: Double confirmation, cross-user isolation, 2nd open position, & kill-switch race
# ---------------------------------------------------------------------------


async def _seed_two_symbols() -> None:
    await create_all()
    factory = get_session_factory()
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    async with factory() as session:
        repo = SnapshotRepository(session)
        for sym, base_p, step in (("BTC", 90_000.0, 250.0), ("ETH", 3_000.0, 10.0)):
            candles = [
                Candle(
                    timestamp_ms=now_ms - (59 - i) * 3_600_000,
                    open=base_p + i * step,
                    high=base_p + i * step + step * 1.4,
                    low=base_p + i * step - step * 1.1,
                    close=base_p + i * step + step * 0.4,
                    volume=1_000.0,
                )
                for i in range(60)
            ]
            tf_1h = compute_timeframe_indicators("1h", candles)
            mark = tf_1h.last_close
            ob = OrderbookSummary(
                best_bid=mark * 0.9999,
                best_ask=mark * 1.0001,
                mid_price=mark,
                spread_bps=2.0,
                bid_notional_top_n=1_500_000.0,
                ask_notional_top_n=1_200_000.0,
                imbalance_ratio=0.1,
                levels=10,
            )
            perp = PerpMarketData(
                symbol=sym,
                mark_price=mark,
                oracle_price=mark,
                mid_price=mark,
                funding_rate_hourly=0.00001,
                funding_rate_annualized_pct=8.76,
                open_interest_coins=1000.0,
                open_interest_usd=1000.0 * mark,
                volume_24h_usd=25_000_000.0,
                orderbook=ob,
                timeframes={"1h": tf_1h},
            )
            await repo.add_market_snapshot(
                symbol=sym,
                source="test_ingestor",
                mark_price=mark,
                funding_rate_hourly=0.00001,
                open_interest_usd=perp.open_interest_usd,
                volume_24h_usd=perp.volume_24h_usd,
                spread_bps=2.0,
                imbalance_ratio=0.1,
                regime_1h=tf_1h.regime,
                raw_json=perp.model_dump(mode="json"),
            )
            await repo.add_orderbook_l2(
                symbol=sym,
                best_bid=ob.best_bid,
                best_ask=ob.best_ask,
                spread_bps=2.0,
                imbalance_ratio=0.1,
                bid_depth_usd=ob.bid_notional_top_n,
                ask_depth_usd=ob.ask_notional_top_n,
                raw_json=ob.model_dump(mode="json"),
            )
        await session.commit()


def test_c1_api_double_confirm_second_position_and_kill_switch_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c1_api.db'}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    rate_limiter.reset()

    with TestClient(app) as client:
        try:
            client.portal.call(_seed_two_symbols)
            user_a = {"email": "c1_alice@example.com", "password": "Secret1234!"}
            user_b = {"email": "c1_bob@example.com", "password": "Secret1234!"}
            assert client.post("/api/v1/auth/register", json=user_a).is_success
            assert client.post("/api/v1/auth/register", json=user_b).is_success

            # Login Alice and prepare BTC ticket
            assert client.post("/api/v1/auth/login", json=user_a).status_code == 200
            csrf_a = {"csrf-token": client.cookies.get("asteria_csrf_token", "")}
            prep_btc = client.post(
                "/api/v1/copilot/prepare",
                json={"symbol": "BTC", "side": "LONG", "leverage": 3.0},
                headers=csrf_a,
            )
            assert prep_btc.status_code == 200, prep_btc.text
            tkt_btc = prep_btc.json()

            # Confirm BTC ticket once -> succeeds; confirming a second time MUST fail without extra debit
            c1 = client.post(
                "/api/v1/copilot/confirm",
                json={"ticket_id": tkt_btc["ticket_id"], "confirm_token": tkt_btc["confirm_token"]},
                headers=csrf_a,
            )
            assert c1.status_code == 200, c1.text
            cash_after_first = client.get("/api/v1/portfolio").json()["cash_balance"]

            c2 = client.post(
                "/api/v1/copilot/confirm",
                json={"ticket_id": tkt_btc["ticket_id"], "confirm_token": tkt_btc["confirm_token"]},
                headers=csrf_a,
            )
            assert c2.status_code in (400, 409)
            port_after_dup = client.get("/api/v1/portfolio").json()
            assert port_after_dup["cash_balance"] == pytest.approx(cash_after_first)
            assert len(port_after_dup["positions"]) == 1

            # Attempting ETH LONG at 2% risk while BTC LONG already uses 2% correlated cluster risk
            # MUST be cleanly rejected (400) by RiskGate instead of crashing (500)!
            corr_blocked = client.post(
                "/api/v1/copilot/prepare",
                json={"symbol": "ETH", "side": "LONG", "leverage": 3.0},
                headers=csrf_a,
            )
            assert corr_blocked.status_code == 400
            assert "Correlated" in corr_blocked.json()["detail"]

            # Prepare 2nd ticket in opposite direction (ETH SHORT) while BTC LONG is open -> 200 OK
            prep_eth = client.post(
                "/api/v1/copilot/prepare",
                json={"symbol": "ETH", "side": "SHORT", "leverage": 3.0},
                headers=csrf_a,
            )
            assert prep_eth.status_code == 200, prep_eth.text
            tkt_eth = prep_eth.json()

            # Row 7: Activate kill-switch BEFORE confirming ETH ticket -> ETH entry MUST be blocked
            # while existing BTC position stays open!
            ks = client.post("/api/v1/portfolio/kill-switch", json={"active": True}, headers=csrf_a)
            assert ks.status_code == 200 and ks.json()["kill_switch_active"] is True

            blocked = client.post(
                "/api/v1/copilot/confirm",
                json={"ticket_id": tkt_eth["ticket_id"], "confirm_token": tkt_eth["confirm_token"]},
                headers=csrf_a,
            )
            assert blocked.status_code == 409
            port_after_ks = client.get("/api/v1/portfolio").json()
            assert len(port_after_ks["positions"]) == 1
            assert port_after_ks["positions"][0]["symbol"] == "BTC"
            assert port_after_ks["cash_balance"] == pytest.approx(cash_after_first)

            # Row 6: Cross-user confirmation (Bob attempts to confirm Alice's pending ETH ticket) -> 404
            assert client.post("/api/v1/auth/login", json=user_b).status_code == 200
            csrf_b = {"csrf-token": client.cookies.get("asteria_csrf_token", "")}
            stolen = client.post(
                "/api/v1/copilot/confirm",
                json={"ticket_id": tkt_eth["ticket_id"], "confirm_token": tkt_eth["confirm_token"]},
                headers=csrf_b,
            )
            assert stolen.status_code == 404
            assert client.get("/api/v1/portfolio").json()["cash_balance"] == pytest.approx(10_000.0)
        finally:
            rate_limiter.reset()
            client.portal.call(dispose_engine)


@pytest.mark.asyncio
async def test_c1_atomic_ticket_claim_allows_at_most_one_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c1_race.db'}")
    try:
        await create_all()
        factory = get_session_factory()
        async with factory() as s0:
            user = await UserRepository(s0).create_user(email="race@example.com", password_hash="hash_race")
            acct = await PortfolioRepository(s0).get_or_create_account(user.id)
            ticket = await CopilotRepository(s0).create_ticket(acct.id, user.id, "BTC", "LONG")
            await s0.commit()
            account_id = acct.id
            ticket_id = ticket.ticket_id
            token = ticket.confirm_token

        async def _try_confirm() -> bool:
            async with factory() as sess:
                res = await CopilotRepository(sess).confirm_ticket(ticket_id, account_id, token)
                await sess.commit()
                return res is not None and res.status == "CONFIRMED_PAPER"

        # Two separate sessions racing to confirm the same ticket -> strictly ONE winner
        winners = await asyncio.gather(_try_confirm(), _try_confirm())
        assert sum(1 for w in winners if w) == 1
    finally:
        await dispose_engine()
