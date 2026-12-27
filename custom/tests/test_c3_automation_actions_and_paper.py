"""C3 tests: idempotent automation actions, optimistic locking, emergency_stop safety, and opt-in paper execution."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from custom.api.main import app
from custom.api.security import rate_limiter
from custom.data.schemas import Candle
from custom.engine.models import RiskConfig, TradeProposal
from custom.storage.db import create_all, dispose_engine, get_session_factory
from custom.storage.repositories import (
    AutomationRepository,
    PortfolioRepository,
    SnapshotRepository,
    UserRepository,
)
from custom.workers.autonomous_core import evaluate_account_closed_candle


def _closed_candles(now_utc: datetime, *, base_price: float = 95_000.0, step: float = 120.0) -> list[Candle]:
    latest_close = now_utc - timedelta(minutes=5)
    latest_open_ms = int((latest_close - timedelta(hours=1)).timestamp() * 1000)
    hour_ms = 3_600_000
    return [
        Candle(
            timestamp_ms=latest_open_ms - (39 - i) * hour_ms,
            open=base_price + i * step,
            high=base_price + i * step + step * 1.4,
            low=base_price + i * step - step * 1.1,
            close=base_price + i * step + step * 0.5,
            volume=1800.0,
        )
        for i in range(40)
    ]


def _approved_long_proposal(_strategy: str, _cfg: RiskConfig, snap, symbol: str) -> TradeProposal:
    mark = snap.markets[symbol].mark_price
    return TradeProposal(
        symbol=symbol,
        side="LONG",
        entry_price=mark,
        stop_loss=mark * 0.98,
        take_profit=mark * 1.06,
        requested_leverage=3.0,
        atr_value=mark * 0.01,
        thesis="C3 deterministic LONG test setup",
    )


def test_c3_actions_idempotency_version_conflict_csrf_and_emergency_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c3_actions.db'}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    rate_limiter.reset()

    with TestClient(app) as client:
        try:
            client.portal.call(create_all)
            alice = {"email": "c3_alice@example.com", "password": "Secret1234!"}
            bob = {"email": "c3_bob@example.com", "password": "Secret1234!"}
            assert client.post("/api/v1/auth/register", json=alice).is_success
            assert client.post("/api/v1/auth/register", json=bob).is_success

            # Unauthenticated 401
            unauth = client.post(
                "/api/v1/automation/actions",
                json={"action": "start", "request_id": "req-unauth", "expected_version": 1},
            )
            assert unauth.status_code == 401

            # Login Alice
            assert client.post("/api/v1/auth/login", json=alice).status_code == 200
            csrf_a = {"csrf-token": client.cookies.get("asteria_csrf_token", "")}

            # Missing CSRF -> 403
            no_csrf = client.post(
                "/api/v1/automation/actions",
                json={"action": "start", "request_id": "req-nocsrf", "expected_version": 1},
            )
            assert no_csrf.status_code == 403

            # Default state is stopped / observe (automated paper orders OFF by default)
            init_st = client.get("/api/v1/automation/status").json()
            assert init_st["state"] == "stopped"
            assert init_st["mode"] == "observe"
            assert init_st["version"] == 1
            assert init_st["allowed_actions"] == ["start"]

            # Disallowed transition while stopped -> 403
            bad_pause = client.post(
                "/api/v1/automation/actions",
                json={"action": "pause", "request_id": "req-bad-pause", "expected_version": 1},
                headers=csrf_a,
            )
            assert bad_pause.status_code == 403

            # Start in default observe mode -> version 2, state running
            start_1 = client.post(
                "/api/v1/automation/actions",
                json={"action": "start", "request_id": "req-start-1", "expected_version": 1},
                headers=csrf_a,
            )
            assert start_1.status_code == 200, start_1.text
            st_v2 = start_1.json()
            assert st_v2["state"] == "running"
            assert st_v2["mode"] == "observe"
            assert st_v2["version"] == 2
            assert st_v2["allowed_actions"] == ["pause", "emergency_stop"]

            # Idempotent retry with EXACT same request_id -> returns cached v2 without bumping version
            start_replay = client.post(
                "/api/v1/automation/actions",
                json={"action": "start", "request_id": "req-start-1", "expected_version": 1},
                headers=csrf_a,
            )
            assert start_replay.status_code == 200
            assert start_replay.json() == st_v2

            # Reusing same request_id for a DIFFERENT action -> 409 Conflict
            req_collision = client.post(
                "/api/v1/automation/actions",
                json={"action": "pause", "request_id": "req-start-1", "expected_version": 2},
                headers=csrf_a,
            )
            assert req_collision.status_code == 409

            # Stale expected_version (double-tab conflict) -> 409 Conflict
            stale_ver = client.post(
                "/api/v1/automation/actions",
                json={"action": "pause", "request_id": "req-pause-stale", "expected_version": 1},
                headers=csrf_a,
            )
            assert stale_ver.status_code == 409

            # Pause -> version 3
            paused = client.post(
                "/api/v1/automation/actions",
                json={"action": "pause", "request_id": "req-pause-1", "expected_version": 2},
                headers=csrf_a,
            )
            assert paused.status_code == 200
            assert paused.json()["state"] == "paused"
            assert paused.json()["version"] == 3

            # Resume without fresh market snapshot -> 403 Forbidden
            resume_no_data = client.post(
                "/api/v1/automation/actions",
                json={"action": "resume", "request_id": "req-resume-stale", "expected_version": 3},
                headers=csrf_a,
            )
            assert resume_no_data.status_code == 403

            # Seed fresh BTC snapshot + open one manual paper position to verify emergency_stop preserves it
            async def _seed_fresh_and_open_pos():
                factory = get_session_factory()
                async with factory() as sess:
                    await SnapshotRepository(sess).add_market_snapshot(
                        symbol="BTC",
                        source="test_ingestor",
                        mark_price=96_000.0,
                        funding_rate_hourly=0.00001,
                        open_interest_usd=100_000_000.0,
                        volume_24h_usd=50_000_000.0,
                        spread_bps=1.5,
                        imbalance_ratio=0.05,
                        regime_1h="trending",
                        raw_json={},
                    )
                    ua = await UserRepository(sess).get_by_email("c3_alice@example.com")
                    assert ua is not None
                    port = PortfolioRepository(sess)
                    acct = await port.get_or_create_account(ua.id)
                    await port.open_position(
                        acct,
                        symbol="BTC",
                        side="LONG",
                        size_coins=0.05,
                        entry_price=96_000.0,
                        stop_loss=94_000.0,
                        take_profit=102_000.0,
                        liquidation_price=65_000.0,
                        margin_locked_usd=1600.0,
                        entry_fee_usd=2.4,
                    )
                    await sess.commit()

            client.portal.call(_seed_fresh_and_open_pos)

            # Now resume succeeds -> version 4
            resumed = client.post(
                "/api/v1/automation/actions",
                json={"action": "resume", "request_id": "req-resume-ok", "expected_version": 3},
                headers=csrf_a,
            )
            assert resumed.status_code == 200
            assert resumed.json()["state"] == "running"
            assert resumed.json()["version"] == 4

            # Emergency stop -> version 5, state stopped, open position NOT auto-liquidated!
            estop = client.post(
                "/api/v1/automation/actions",
                json={"action": "emergency_stop", "request_id": "req-estop-1", "expected_version": 4},
                headers=csrf_a,
            )
            assert estop.status_code == 200
            assert estop.json()["state"] == "stopped"
            assert estop.json()["reason"] == "emergency_stop"
            assert estop.json()["version"] == 5

            port_after_estop = client.get("/api/v1/portfolio").json()
            assert len(port_after_estop["positions"]) == 1
            assert port_after_estop["positions"][0]["symbol"] == "BTC"

            # Restart after emergency_stop WITHOUT acknowledgement -> 403 Forbidden
            restart_unack = client.post(
                "/api/v1/automation/actions",
                json={"action": "start", "request_id": "req-restart-unack", "expected_version": 5},
                headers=csrf_a,
            )
            assert restart_unack.status_code == 403

            # Restart WITH explicit acknowledge_emergency_stop=True -> 200 OK (version 6)
            restart_ack = client.post(
                "/api/v1/automation/actions",
                json={
                    "action": "start",
                    "request_id": "req-restart-ack",
                    "expected_version": 5,
                    "acknowledge_emergency_stop": True,
                },
                headers=csrf_a,
            )
            assert restart_ack.status_code == 200
            assert restart_ack.json()["state"] == "running"
            assert restart_ack.json()["version"] == 6

            # Bob is completely isolated and can reuse the exact same request_id ("req-start-1") independently
            assert client.post("/api/v1/auth/login", json=bob).status_code == 200
            csrf_b = {"csrf-token": client.cookies.get("asteria_csrf_token", "")}
            bob_st = client.get("/api/v1/automation/status").json()
            assert bob_st["state"] == "stopped" and bob_st["version"] == 1
            bob_start = client.post(
                "/api/v1/automation/actions",
                json={"action": "start", "request_id": "req-start-1", "expected_version": 1},
                headers=csrf_b,
            )
            assert bob_start.status_code == 200 and bob_start.json()["version"] == 2
        finally:
            rate_limiter.reset()
            client.portal.call(dispose_engine)


@pytest.mark.asyncio
async def test_c3_paper_mode_two_workers_single_order_and_emergency_stop_blocks_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c3_paper.db'}")
    try:
        await create_all()
        factory = get_session_factory()
        now = datetime(2026, 12, 27, 18, 10, tzinfo=timezone.utc)
        candles = _closed_candles(now)

        async with factory() as s0:
            user = await UserRepository(s0).create_user(email="c3_paper@example.com", password_hash="hash_p")
            acct = await PortfolioRepository(s0).get_or_create_account(user.id, initial_equity=10_000.0)
            auto_repo = AutomationRepository(s0)
            await auto_repo.apply_action(
                user_id=user.id,
                account_id=acct.id,
                action="start",
                request_id="req-paper-start",
                expected_version=1,
                requested_mode="paper",
                kill_switch_active=False,
                now_utc=now,
            )
            await s0.commit()
            user_id, account_id = user.id, acct.id

        # Two workers compete for the same closed candle in opt-in paper mode -> strictly ONE order & ONE debit
        async def _run_paper_worker():
            async with factory() as sess:
                return await evaluate_account_closed_candle(
                    sess,
                    user_id=user_id,
                    account_id=account_id,
                    candles=candles,
                    now_utc=now,
                    proposal_fn=_approved_long_proposal,
                )

        r1, r2 = await asyncio.gather(_run_paper_worker(), _run_paper_worker())
        completed = [r for r in (r1, r2) if r.status == "completed"]
        skipped = [r for r in (r1, r2) if r.status == "already_claimed"]
        assert len(completed) == 1 and len(skipped) == 1
        assert completed[0].outcome == "PAPER_ORDER"
        assert completed[0].order_position_id is not None

        async with factory() as s_chk:
            positions = await PortfolioRepository(s_chk).list_positions(user_id)
            acct_after = await PortfolioRepository(s_chk).get_account(user_id)
            decisions = await AutomationRepository(s_chk).list_decisions(user_id)
            assert len(positions) == 1
            assert positions[0].id == completed[0].order_position_id
            assert acct_after is not None and acct_after.cash_balance < 10_000.0
            assert len(decisions) == 1 and decisions[0].order_position_id == positions[0].id
            cash_after_order = acct_after.cash_balance

        # Trigger emergency_stop -> next closed candle MUST NOT open any new order,
        # and existing BTC position remains open!
        async with factory() as s_stop:
            await AutomationRepository(s_stop).apply_action(
                user_id=user_id,
                account_id=account_id,
                action="emergency_stop",
                request_id="req-paper-estop",
                expected_version=2,
                now_utc=now + timedelta(minutes=10),
            )
            await s_stop.commit()

        now_next = now + timedelta(hours=1)
        async with factory() as s_next:
            res_stopped = await evaluate_account_closed_candle(
                s_next,
                user_id=user_id,
                account_id=account_id,
                candles=_closed_candles(now_next),
                now_utc=now_next,
                proposal_fn=_approved_long_proposal,
            )
            assert res_stopped.status == "skipped_stopped"
            positions_still = await PortfolioRepository(s_next).list_positions(user_id)
            acct_still = await PortfolioRepository(s_next).get_account(user_id)
            assert len(positions_still) == 1
            assert acct_still is not None and acct_still.cash_balance == pytest.approx(cash_after_order)
    finally:
        await dispose_engine()
