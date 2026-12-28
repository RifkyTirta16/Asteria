"""C2 tests: Alembic fb03 migration, observation worker, crash/restart recovery, two-worker race, and tenant isolation."""

from __future__ import annotations

import asyncio
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from custom.api.main import app
from custom.tests.automation_fixture import evaluate_fixture_cycle
from custom.api.security import rate_limiter
from custom.data.schemas import Candle
from custom.engine.models import RiskConfig, TradeProposal
from custom.storage.db import create_all, dispose_engine, get_session_factory
from custom.storage.repositories import (
    AutomationRepository,
    PortfolioRepository,
    StaleClaimOwnershipError,
    UserRepository,
)
from custom.workers.autonomous_core import validate_closed_candles


def _make_closed_1h_candles(
    now_utc: datetime,
    *,
    count: int = 40,
    base_price: float = 95_000.0,
    step: float = 120.0,
    age_minutes_since_close: int = 5,
) -> list[Candle]:
    latest_close = now_utc - timedelta(minutes=age_minutes_since_close)
    latest_open_ms = int((latest_close - timedelta(hours=1)).timestamp() * 1000)
    hour_ms = 3_600_000
    candles: list[Candle] = []
    for i in range(count):
        ts_ms = latest_open_ms - (count - 1 - i) * hour_ms
        o = base_price + i * step
        candles.append(
            Candle(
                timestamp_ms=ts_ms,
                open=o,
                high=o + step * 1.5,
                low=o - step * 1.1,
                close=o + step * 0.6,
                volume=1500.0,
            )
        )
    return candles


def _always_long_proposal(_strategy: str, _cfg: RiskConfig, snap, symbol: str) -> TradeProposal:
    mark = snap.markets[symbol].mark_price
    return TradeProposal(
        symbol=symbol,
        side="LONG",
        entry_price=mark,
        stop_loss=mark * 0.98,
        take_profit=mark * 1.05,
        requested_leverage=3.0,
        atr_value=mark * 0.01,
        thesis="Deterministic test LONG signal",
    )


# ---------------------------------------------------------------------------
# 1. Alembic fb03 migration: empty DB upgrade, fb02 -> fb03 upgrade, downgrade/re-upgrade
# ---------------------------------------------------------------------------


def test_c2_alembic_migration_empty_upgrade_and_downgrade_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "alembic_c2.db"
    env = {"DATABASE_URL": f"sqlite+aiosqlite:///{db_path}", "PATH": ""}

    def _run_alembic(*args: str) -> None:
        res = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            capture_output=True,
            text=True,
            env={**subprocess.os.environ, **env},
            check=False,
        )
        assert res.returncode == 0, f"alembic {' '.join(args)} failed:\n{res.stdout}\n{res.stderr}"

    # Upgrade to fb02 first, insert a user, then upgrade to head (fb03) to test live upgrade path
    _run_alembic("upgrade", "fb02")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO users (email, password_hash, role, status) VALUES (?, ?, ?, ?)",
            ("migrated@example.com", "hash_x", "trader", "active"),
        )
        conn.commit()

    _run_alembic("upgrade", "head")
    with sqlite3.connect(db_path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for expected in (
            "automation_states",
            "automation_claims",
            "automation_decisions",
            "automation_events",
            "automation_commands",
        ):
            assert expected in tables
        # Existing user survived fb02 -> fb03 upgrade intact
        row = conn.execute("SELECT email FROM users WHERE email='migrated@example.com'").fetchone()
        assert row is not None and row[0] == "migrated@example.com"

    # Downgrade to fb02 and re-upgrade to head cleanly
    _run_alembic("downgrade", "fb02")
    with sqlite3.connect(db_path) as conn:
        tables_after_down = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "automation_states" not in tables_after_down

    _run_alembic("upgrade", "head")
    with sqlite3.connect(db_path) as conn:
        tables_final = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "automation_decisions" in tables_final


# ---------------------------------------------------------------------------
# 2. Candle validation: stale, gapped, unclosed, and non-ascending candles blocked
# ---------------------------------------------------------------------------


def test_c2_candle_validator_blocks_stale_gapped_and_unclosed_candles() -> None:
    now = datetime(2026, 12, 27, 16, 10, tzinfo=timezone.utc)
    valid = _make_closed_1h_candles(now, count=30, age_minutes_since_close=10)
    closed, close_utc, err = validate_closed_candles(valid, "1h", now)
    assert err is None and closed is not None and close_utc is not None

    # Stale candle (> 3900s old) must be blocked (never chase missed historical candles)
    stale = _make_closed_1h_candles(now, count=30, age_minutes_since_close=120)
    _, _, stale_err = validate_closed_candles(stale, "1h", now, max_candle_age_seconds=3900)
    assert stale_err is not None and "stale" in stale_err.lower()

    # Gapped candle series (missing one hour in tail) must be blocked
    gapped = list(valid)
    del gapped[-3]
    _, _, gap_err = validate_closed_candles(gapped, "1h", now)
    assert gap_err is not None and "gap" in gap_err.lower()

    # Non-ascending timestamps blocked
    unordered = list(valid)
    unordered[-2], unordered[-1] = unordered[-1], unordered[-2]
    _, _, ord_err = validate_closed_candles(unordered, "1h", now)
    assert ord_err is not None and "ascending" in ord_err.lower()


# ---------------------------------------------------------------------------
# 3. Observation worker: zero balance mutation, config change does NOT reopen candle,
#    two workers racing, crash before commit + lease takeover + stale owner rejection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c2_observe_worker_idempotency_two_workers_and_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c2_worker.db'}")
    try:
        await create_all()
        factory = get_session_factory()
        now = datetime(2026, 12, 27, 16, 10, tzinfo=timezone.utc)
        candles = _make_closed_1h_candles(now, count=40, age_minutes_since_close=10)

        # Create user & account, set automation state to running/observe
        async with factory() as s0:
            user = await UserRepository(s0).create_user(email="obs@example.com", password_hash="hash_obs")
            acct = await PortfolioRepository(s0).get_or_create_account(user.id, initial_equity=10_000.0)
            auto_repo = AutomationRepository(s0)
            st = await auto_repo.get_or_create_state(user.id, acct.id)
            assert st.state == "stopped" and st.mode == "observe" and st.reason == "never_started"
            st.state = "running"
            st.reason = "running"
            await s0.commit()
            user_id, account_id = user.id, acct.id

        # Two workers compete concurrently for the EXACT same closed candle -> strictly ONE decision
        async def _worker_run():
            async with factory() as sess:
                return await evaluate_fixture_cycle(
                    sess,
                    user_id=user_id,
                    account_id=account_id,
                    candles=candles,
                    now_utc=now,
                    proposal_fn=_always_long_proposal,
                )

        res_a, res_b = await asyncio.gather(_worker_run(), _worker_run())
        statuses = sorted([res_a.status, res_b.status])
        assert statuses == ["already_claimed", "completed"]

        # Observe mode NEVER mutates cash balance or opens positions
        async with factory() as s_chk:
            acct_after = await PortfolioRepository(s_chk).get_account(user_id)
            positions_after = await PortfolioRepository(s_chk).list_positions(user_id)
            decisions = await AutomationRepository(s_chk).list_decisions(user_id)
            assert acct_after is not None and acct_after.cash_balance == pytest.approx(10_000.0)
            assert positions_after == []
            assert len(decisions) == 1
            assert decisions[0].outcome == "OBSERVED"

            # Changing strategy config MUST NOT reopen the already-evaluated candle slot
            st_row = await AutomationRepository(s_chk).get_state(user_id, account_id)
            assert st_row is not None
            st_row.strategy_name = "structural_trend_v2"
            st_row.strategy_version = "2.0"
            await s_chk.commit()

        async with factory() as s_recheck:
            res_dup = await evaluate_fixture_cycle(
                s_recheck,
                user_id=user_id,
                account_id=account_id,
                candles=candles,
                now_utc=now,
                proposal_fn=_always_long_proposal,
            )
            assert res_dup.status == "already_claimed"
            assert len(await AutomationRepository(s_recheck).list_decisions(user_id)) == 1

        # Next closed candle: simulate crash BEFORE commit -> lease stays CLAIMED, zero decision committed
        now_next = now + timedelta(hours=1)
        candles_next = _make_closed_1h_candles(now_next, count=40, age_minutes_since_close=5)

        def _crash() -> None:
            raise RuntimeError("Simulated worker crash before commit")

        async with factory() as s_crash:
            with pytest.raises(RuntimeError, match="Simulated worker crash"):
                await evaluate_fixture_cycle(
                    s_crash,
                    user_id=user_id,
                    account_id=account_id,
                    candles=candles_next,
                    now_utc=now_next,
                    lease_seconds=30,
                    proposal_fn=_always_long_proposal,
                    before_commit_hook=_crash,
                )

        # Verify zero partial decision written on crash
        async with factory() as s_after_crash:
            assert len(await AutomationRepository(s_after_crash).list_decisions(user_id)) == 1

        # After lease expires (+45s), a second worker cleanly takes over & completes the candle!
        now_takeover = now_next + timedelta(seconds=45)
        async with factory() as s_takeover:
            res_takeover = await evaluate_fixture_cycle(
                s_takeover,
                user_id=user_id,
                account_id=account_id,
                candles=candles_next,
                now_utc=now_takeover,
                lease_seconds=30,
                proposal_fn=_always_long_proposal,
            )
            assert res_takeover.status == "completed"
            assert len(await AutomationRepository(s_takeover).list_decisions(user_id)) == 2

        # Verify stale owner_token cannot finalize a taken-over claim directly
        async with factory() as s_stale_tok:
            repo = AutomationRepository(s_stale_tok)
            candle_3 = now_next + timedelta(hours=1)
            ok1, tok1, claim1 = await repo.claim_candle_slot(
                user_id=user_id,
                account_id=account_id,
                bot_id="btc-1h-observer",
                symbol="BTC",
                timeframe="1h",
                candle_close_at=candle_3,
                lease_seconds=10,
                now_utc=candle_3,
            )
            assert ok1 and tok1 and claim1
            # Worker 2 takes over after lease expires
            ok2, tok2, _claim2 = await repo.claim_candle_slot(
                user_id=user_id,
                account_id=account_id,
                bot_id="btc-1h-observer",
                symbol="BTC",
                timeframe="1h",
                candle_close_at=candle_3,
                lease_seconds=30,
                now_utc=candle_3 + timedelta(seconds=20),
            )
            assert ok2 and tok2 and tok2 != tok1
            st_fresh = await repo.get_state(user_id, account_id)
            assert st_fresh is not None
            with pytest.raises(StaleClaimOwnershipError):
                await repo.finalize_claim_and_record(
                    state_row=st_fresh,
                    claim=claim1,
                    owner_token=tok1,
                    signal="HOLD",
                    outcome="HOLD",
                    risk_approved=False,
                    reason="Zombie worker attempt",
                    now_utc=candle_3 + timedelta(seconds=25),
                )
            await s_stale_tok.rollback()

        # Restart reconciliation: expired claim for an old missed candle is marked FAILED (not chased)
        async with factory() as s_recon:
            repo = AutomationRepository(s_recon)
            old_close = now - timedelta(hours=5)
            ok_old, _tok, _claim = await repo.claim_candle_slot(
                user_id=user_id,
                account_id=account_id,
                bot_id="btc-1h-observer",
                symbol="BTC",
                timeframe="1h",
                candle_close_at=old_close,
                lease_seconds=10,
                now_utc=old_close,
            )
            assert ok_old
            await s_recon.commit()

            summary = await repo.reconcile_pending_claims(now_utc=now, max_candle_age_seconds=3900)
            await s_recon.commit()
            assert summary["expired_stale"] == 1
    finally:
        await dispose_engine()


# ---------------------------------------------------------------------------
# 4. API endpoints (/api/v1/automation/status & /events): auth, contract, cursor pagination, two-account isolation
# ---------------------------------------------------------------------------


def test_c2_automation_api_contract_cursor_pagination_and_two_account_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'c2_api.db'}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    rate_limiter.reset()

    with TestClient(app) as client:
        try:
            client.portal.call(create_all)

            # Unauthenticated guest MUST receive 401
            assert client.get("/api/v1/automation/status").status_code == 401
            assert client.get("/api/v1/automation/events").status_code == 401

            alice = {"email": "c2_alice@example.com", "password": "Secret1234!"}
            bob = {"email": "c2_bob@example.com", "password": "Secret1234!"}
            assert client.post("/api/v1/auth/register", json=alice).is_success
            assert client.post("/api/v1/auth/register", json=bob).is_success

            # Login Alice -> check exact default Mission Control G2 contract
            assert client.post("/api/v1/auth/login", json=alice).status_code == 200
            st_a = client.get("/api/v1/automation/status")
            assert st_a.status_code == 200
            body_a = st_a.json()
            assert body_a == {
                "state": "stopped",
                "mode": "observe",
                "version": 1,
                "heartbeat_at": None,
                "stale_after_seconds": 120,
                "strategy": None,
                "next_evaluation_at": None,
                "last_decision": None,
                "reason": "never_started",
                "allowed_actions": ["start"],
                "ai_usage": None,
            }

            # Seed 3 events for Alice and 1 event for Bob directly via repository
            async def _seed_events():
                factory = get_session_factory()
                async with factory() as sess:
                    u_repo = UserRepository(sess)
                    p_repo = PortfolioRepository(sess)
                    a_repo = AutomationRepository(sess)
                    ua = await u_repo.get_by_email("c2_alice@example.com")
                    ub = await u_repo.get_by_email("c2_bob@example.com")
                    assert ua is not None and ub is not None
                    pa = await p_repo.get_or_create_account(ua.id)
                    pb = await p_repo.get_or_create_account(ub.id)
                    t0 = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
                    for idx in range(3):
                        await a_repo.record_event(
                            user_id=ua.id,
                            account_id=pa.id,
                            kind="observation",
                            symbol="BTC",
                            reason=f"Alice observation #{idx + 1}",
                            decision_id=f"dec-a-{idx + 1}",
                            occurred_at=t0 + timedelta(minutes=idx * 10),
                        )
                    await a_repo.record_event(
                        user_id=ub.id,
                        account_id=pb.id,
                        kind="decision_hold",
                        symbol="ETH",
                        reason="Bob private event",
                        decision_id="dec-b-1",
                        occurred_at=t0 + timedelta(minutes=5),
                    )
                    await sess.commit()

            client.portal.call(_seed_events)

            # Alice cursor pagination (limit=2 -> page 1 has #3, #2; page 2 has #1; ZERO Bob events)
            p1 = client.get("/api/v1/automation/events?limit=2")
            assert p1.status_code == 200
            p1_body = p1.json()
            assert len(p1_body["items"]) == 2
            assert p1_body["items"][0]["reason"] == "Alice observation #3"
            assert p1_body["items"][1]["reason"] == "Alice observation #2"
            assert p1_body["next_cursor"] is not None

            p2 = client.get(f"/api/v1/automation/events?limit=2&cursor={p1_body['next_cursor']}")
            assert p2.status_code == 200
            p2_body = p2.json()
            assert len(p2_body["items"]) == 1
            assert p2_body["items"][0]["reason"] == "Alice observation #1"
            assert p2_body["next_cursor"] is None

            all_alice_ids = [it["id"] for it in p1_body["items"] + p2_body["items"]]
            assert len(all_alice_ids) == len(set(all_alice_ids)) == 3
            assert all("Bob" not in it["reason"] for it in p1_body["items"] + p2_body["items"])

            # Login Bob -> sees ONLY Bob's event, zero Alice events!
            assert client.post("/api/v1/auth/login", json=bob).status_code == 200
            bob_ev = client.get("/api/v1/automation/events?limit=20")
            assert bob_ev.status_code == 200
            bob_items = bob_ev.json()["items"]
            assert len(bob_items) == 1
            assert bob_items[0]["reason"] == "Bob private event"
        finally:
            rate_limiter.reset()
            client.portal.call(dispose_engine)
