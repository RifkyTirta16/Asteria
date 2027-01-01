"""M4 Verification Suite: Decision Journal, Separate Evaluations, Redaction, and Atomic AI Budget.

Covers every mandatory scenario in `docs/AI_MEMORY.md`:
1. Secret/cookie/prompt/`<think>` redaction & measurable factor sanitization.
2. Strict two-account isolation, immutable original decisions, HOLD-never-profitable invariant,
   transparent sample/missing-eval reporting, and anti-look-ahead replay (`as_of`).
3. Two concurrent requests racing at the exact daily quota boundary (atomic lock),
   provider timeout holding `UNCERTAIN_BILLING` reservation, missing tariff blocking,
   and UTC month rollover (`2026-12-31` -> `2027-01-01`).
4. Worker default AI-off behavior, deterministic fallback on timeout when allowed,
   forced `HOLD` when `ai_requires_opinion=True`, live `ai_usage` on `/automation/status`,
   policy update, redacted JSON export, and memory deletion without bypassing active billing quotas.
5. Alembic `fb03 -> fb04 -> fb03 -> fb04` migration roundtrip.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from custom.api.main import app
from custom.tests.automation_fixture import evaluate_fixture_cycle
from custom.api.security import rate_limiter
from custom.data.schemas import Candle
from custom.engine.models import RiskConfig, TradeProposal
from custom.storage.db import Base, dispose_engine, get_session_factory
from custom.storage.repos.ai_memory import (
    AIMemoryRepository,
    compute_ai_cost_usd,
    redact_memory_text,
    sanitize_decision_factors,
)
from custom.storage.repositories import AutomationRepository, PortfolioRepository, UserRepository
from custom.workers.autonomous_core import (
    AIAdviceOutcome,
    AIAdvisorTimeoutError,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_candles(close_utc: datetime, count: int = 40, base_price: float = 95_000.0) -> list[Candle]:
    latest_open_ms = int((close_utc - timedelta(hours=1)).timestamp() * 1000)
    out: list[Candle] = []
    for i in range(count):
        ts = latest_open_ms - (count - 1 - i) * 3_600_000
        px = base_price + i * 90.0
        out.append(
            Candle(
                timestamp_ms=ts,
                open=px,
                high=px + 140.0,
                low=px - 100.0,
                close=px + 45.0,
                volume=1200.0,
            )
        )
    return out


def _long_proposal_fn(_strat: str, _cfg: RiskConfig, snap, sym: str) -> TradeProposal:
    mark = snap.markets[sym].mark_price
    return TradeProposal(
        symbol=sym,
        side="LONG",
        entry_price=mark,
        stop_loss=mark * 0.98,
        take_profit=mark * 1.05,
        requested_leverage=3.0,
        atr_value=mark * 0.01,
        thesis="Deterministic breakout setup",
    )


def _hold_proposal_fn(_strat: str, _cfg: RiskConfig, snap, sym: str) -> TradeProposal:
    mark = snap.markets[sym].mark_price
    return TradeProposal(
        symbol=sym,
        side="PASS",
        entry_price=mark,
        thesis="No edge; stay flat",
    )


async def _register_and_login(client: AsyncClient, email: str, password: str = "SecretPassword123!") -> dict[str, str]:
    reg = await client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert reg.status_code == 200, reg.text
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    csrf = client.cookies.get("asteria_csrf_token") or ""
    assert csrf
    return {"csrf-token": csrf}


def test_m4_redaction_and_factor_sanitization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-live-secret-999999999")
    dirty = (
        "<think>internal chain of thought should never be stored</think> "
        "Error calling https://api.example.com?api_key=abc123xyz with "
        "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig and Cookie: asteria_access=jwt_secret_val "
        "and key sk-live-secret-999999999 and AIzaSyD_FakeGoogleKey1234567"
    )
    cleaned = redact_memory_text(dirty, max_len=400)
    assert "<think>" not in cleaned
    assert "internal chain of thought" not in cleaned
    assert "abc123xyz" not in cleaned
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "jwt_secret_val" not in cleaned
    assert "sk-live-secret-999999999" not in cleaned
    assert "AIzaSyD_FakeGoogleKey1234567" not in cleaned
    assert "[REDACTED]" in cleaned

    sanitized = sanitize_decision_factors(
        {
            "mark_price": 98500.12345678,
            "adx_14": 28.5,
            "nan_value": float("nan"),
            "raw_prompt": "SYSTEM: you are a trader...",
            "chain_of_thought": "secret reasoning",
            "cookie": "asteria_access=123",
            "api_key": "sk-test-123456789",
            "ai_fallback_reason": "Timeout Bearer secret_token_123",
            "risk_rejection_reasons": ["spread too wide", "ok"],
        }
    )
    assert sanitized["mark_price"] == 98500.123457
    assert sanitized["adx_14"] == 28.5
    assert "nan_value" not in sanitized
    assert "raw_prompt" not in sanitized
    assert "chain_of_thought" not in sanitized
    assert "cookie" not in sanitized
    assert "api_key" not in sanitized
    assert "secret_token_123" not in sanitized["ai_fallback_reason"]
    assert sanitized["risk_rejection_reasons"] == ["spread too wide", "ok"]


@pytest.mark.asyncio
async def test_m4_two_accounts_isolation_and_anti_lookahead_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "m4_isolation.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    rate_limiter.reset()
    await dispose_engine()

    factory = get_session_factory()
    async with factory() as sess:
        conn = await sess.connection()
        await conn.run_sync(Base.metadata.create_all)
        await sess.commit()

    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as alice_client,
        AsyncClient(transport=transport, base_url="http://test") as bob_client,
    ):
        alice_csrf = await _register_and_login(alice_client, "alice_m4@example.com")
        bob_csrf = await _register_and_login(bob_client, "bob_m4@example.com")

        # Start Alice in opt-in paper mode so we generate both PAPER_ORDER and HOLD decisions.
        st_res = await alice_client.post(
            "/api/v1/automation/actions",
            json={
                "action": "start",
                "request_id": "m4-start-alice",
                "expected_version": 1,
                "mode": "paper",
            },
            headers=alice_csrf,
        )
        assert st_res.status_code == 200, st_res.text

        t0 = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(days=2)
        t1 = t0 + timedelta(hours=2)
        t2 = t0 + timedelta(hours=4)

        async with factory() as sess:
            alice = await UserRepository(sess).get_by_email("alice_m4@example.com")
            assert alice is not None
            acct = await PortfolioRepository(sess).get_or_create_account(alice.id)

            res_trade = await evaluate_fixture_cycle(
                sess,
                user_id=alice.id,
                account_id=acct.id,
                candles=_make_candles(t0),
                now_utc=t0 + timedelta(minutes=5),
                proposal_fn=_long_proposal_fn,
            )
            assert res_trade.outcome == "PAPER_ORDER"
            assert res_trade.decision_id is not None

            res_hold = await evaluate_fixture_cycle(
                sess,
                user_id=alice.id,
                account_id=acct.id,
                candles=_make_candles(t1),
                now_utc=t1 + timedelta(minutes=5),
                proposal_fn=_hold_proposal_fn,
            )
            assert res_hold.outcome == "HOLD"
            assert res_hold.decision_id is not None

            # Close Alice's first position so a second PAPER_ORDER can open at t2.
            positions = await PortfolioRepository(sess).list_positions(alice.id)
            for p in positions:
                closed = await PortfolioRepository(sess).close_position(acct, p, exit_price=p.entry_price * 1.02)
                ledger_pnl = closed.realized_pnl_usd
            await sess.commit()

            res_trade_2 = await evaluate_fixture_cycle(
                sess,
                user_id=alice.id,
                account_id=acct.id,
                candles=_make_candles(t2),
                now_utc=t2 + timedelta(minutes=5),
                proposal_fn=_long_proposal_fn,
            )
            assert res_trade_2.outcome == "PAPER_ORDER"
            assert res_trade_2.decision_id is not None

        # Attempting to record fake trade profit on HOLD MUST be rejected (HTTP 400).
        bad_hold_eval = await alice_client.post(
            f"/api/v1/automation/decisions/{res_hold.decision_id}/evaluations",
            json={
                "evaluated_at": (t1 + timedelta(hours=1)).isoformat(),
                "horizon": "1h",
                "position_status": "CLOSED_TP",
                "pnl_after_fees_usd": 120.0,
            },
            headers=alice_csrf,
        )
        assert bad_hold_eval.status_code == 400

        # Valid HOLD evaluation (no trade PnL) succeeds as a separate record.
        ok_hold_eval = await alice_client.post(
            f"/api/v1/automation/decisions/{res_hold.decision_id}/evaluations",
            json={
                "evaluated_at": (t1 + timedelta(hours=1)).isoformat(),
                "horizon": "1h",
                "position_status": "HOLD_NO_TRADE",
                "notes": "Flat candle; HOLD stayed out cleanly.",
            },
            headers=alice_csrf,
        )
        assert ok_hold_eval.status_code == 200, ok_hold_eval.text

        # Record separate evaluation for Trade 1 at t0 + 3h (available before t1 + 2h).
        eval_t1 = await alice_client.post(
            f"/api/v1/automation/decisions/{res_trade.decision_id}/evaluations",
            json={
                "evaluated_at": (t0 + timedelta(hours=3)).isoformat(),
                "horizon": "closed",
                "position_status": "CLOSED_TP",
                "pnl_after_fees_usd": 145.5,
                "funding_usd": -1.2,
                "fees_usd": 4.8,
                "notes": "Closed at TP",
            },
            headers=alice_csrf,
        )
        assert eval_t1.status_code == 200, eval_t1.text

        # Record FUTURE evaluation for Trade 2 at t2 + 12h.
        eval_t2_future = await alice_client.post(
            f"/api/v1/automation/decisions/{res_trade_2.decision_id}/evaluations",
            json={
                "evaluated_at": (t2 + timedelta(hours=12)).isoformat(),
                "horizon": "closed",
                "position_status": "CLOSED_SL",
                "pnl_after_fees_usd": -80.0,
                "notes": "Future evaluation after cutoff",
            },
            headers=alice_csrf,
        )
        assert eval_t2_future.status_code == 200, eval_t2_future.text

        # Anti-look-ahead replay at cutoff = t2 + 1h:
        # Must see Trade 2 decision (candle_close_at = t2 <= cutoff),
        # MUST NOT leak Trade 2's future evaluation (evaluated_at = t2 + 12h > cutoff)!
        cutoff_iso = (t2 + timedelta(hours=1)).isoformat()
        replay_res = await alice_client.get(
            "/api/v1/automation/decisions",
            params={"symbol": "BTC", "timeframe": "1h", "as_of": cutoff_iso},
        )
        assert replay_res.status_code == 200, replay_res.text
        replay_data = replay_res.json()
        assert replay_data["summary"]["total_decisions"] == 3
        assert replay_data["summary"]["evaluated_decisions"] == 2
        assert replay_data["summary"]["missing_evaluations_count"] == 1
        # Only Trade 1's closed evaluation is visible; HOLD never counted as winning trade!
        assert replay_data["summary"]["trade_evaluated_count"] == 1
        assert replay_data["summary"]["trade_win_count"] == 1
        assert replay_data["summary"]["trade_net_pnl_usd"] == 145.5
        assert replay_data["summary"]["sufficient_sample"] is False
        assert any("HOLD" in lim for lim in replay_data["summary"]["limitations"])

        t2_item = next(i for i in replay_data["items"] if i["decision_id"] == res_trade_2.decision_id)
        assert t2_item["evaluations"] == []
        assert isinstance(t2_item["factors"].get("mark_price"), float)

        # Without cutoff the verified ledger result supersedes the first manual evaluation.
        full_res = await alice_client.get("/api/v1/automation/decisions")
        assert full_res.status_code == 200
        full_data = full_res.json()
        assert full_data["summary"]["trade_evaluated_count"] == 2
        assert full_data["summary"]["trade_net_pnl_usd"] == pytest.approx(ledger_pnl - 80.0)

        # Original decision row remains immutable.
        detail_res = await alice_client.get(f"/api/v1/automation/decisions/{res_trade.decision_id}")
        assert detail_res.status_code == 200
        assert detail_res.json()["outcome"] == "PAPER_ORDER"
        assert {ev["method_version"] for ev in detail_res.json()["evaluations"]} == {"ledger_v1", "eval_v1"}

        # Strict two-account isolation: Bob cannot see, evaluate, export, or delete Alice's records.
        bob_list = await bob_client.get("/api/v1/automation/decisions")
        assert bob_list.status_code == 200
        assert bob_list.json()["items"] == []

        bob_detail = await bob_client.get(f"/api/v1/automation/decisions/{res_trade.decision_id}")
        assert bob_detail.status_code == 404

        bob_eval = await bob_client.post(
            f"/api/v1/automation/decisions/{res_trade.decision_id}/evaluations",
            json={"horizon": "4h", "position_status": "OPEN"},
            headers=bob_csrf,
        )
        assert bob_eval.status_code == 404

        bob_del = await bob_client.delete(
            "/api/v1/automation/memory",
            headers=bob_csrf,
        )
        assert bob_del.status_code == 200
        assert bob_del.json()["deleted_decisions"] == 0

        # Alice's decisions remain completely intact after Bob's delete.
        alice_after = await alice_client.get("/api/v1/automation/decisions")
        assert alice_after.json()["summary"]["total_decisions"] == 3

    await dispose_engine()


@pytest.mark.asyncio
async def test_m4_concurrent_budget_boundary_timeout_hold_and_month_rollover(tmp_path: Path) -> None:
    db_file = tmp_path / "m4_budget_race.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    # Seed one user + automation state with daily_limit allowing EXACTLY 1 call (not 2).
    one_call_cost = compute_ai_cost_usd("gemini-2.5-flash", 10_000, 2_000)
    assert one_call_cost is not None and one_call_cost > 0.0
    assert compute_ai_cost_usd("gemini-3.5-flash-lite", 1_000_000, 1_000_000) == pytest.approx(2.80)
    assert compute_ai_cost_usd("gemini-helium", 1_000_000, 1_000_000) == pytest.approx(9.00)
    tight_limit = round(one_call_cost * 1.5, 8)  # 1 call fits, 2 calls exceed!

    async with session_maker() as setup_sess:
        user = await UserRepository(setup_sess).create_user("race@example.com", "hashed_pw_placeholder")
        acct = await PortfolioRepository(setup_sess).get_or_create_account(user.id)
        st = await AutomationRepository(setup_sess).get_or_create_state(user.id, acct.id)
        await AIMemoryRepository(setup_sess).update_ai_policy(
            state_row=st,
            ai_enabled=True,
            daily_limit=tight_limit,
            monthly_limit=tight_limit * 2.0,
            retention_days=30,
        )
        await setup_sess.commit()
        user_id = user.id
        account_id = acct.id

    dec_31 = datetime(2026, 12, 31, 23, 55, tzinfo=timezone.utc)

    # 1. Two concurrent reservations racing at the exact daily quota boundary.
    async def _try_reserve(req_id: str):
        async with session_maker() as s:
            res = await AIMemoryRepository(s).reserve_ai_budget(
                user_id=user_id,
                account_id=account_id,
                request_id=req_id,
                provider="gemini",
                model="gemini-2.5-flash",
                max_input_tokens=10_000,
                max_output_tokens=2_000,
                now_utc=dec_31,
            )
            await s.commit()
            return res

    r1, r2 = await asyncio.gather(_try_reserve("race-req-1"), _try_reserve("race-req-2"))
    allowed_results = [r for r in (r1, r2) if r.allowed]
    blocked_results = [r for r in (r1, r2) if not r.allowed]
    assert len(allowed_results) == 1, f"Expected strictly 1 winner at quota boundary, got {(r1, r2)}"
    assert len(blocked_results) == 1
    assert blocked_results[0].status == "BLOCKED_BUDGET"

    winner = allowed_results[0]
    assert winner.usage_record is not None

    # 2. Simulate provider timeout -> UNCERTAIN_BILLING holds the full reservation!
    async with session_maker() as s:
        rec = await AIMemoryRepository(s).reconcile_ai_usage(
            user_id=user_id,
            usage_id=winner.usage_record.usage_id,
            outcome="uncertain_billing",
            reason="Provider timed out after request dispatch",
            now_utc=dec_31 + timedelta(seconds=30),
        )
        assert rec is not None
        assert rec.status == "UNCERTAIN_BILLING"
        assert rec.actual_cost is None
        assert rec.effective_cost == pytest.approx(one_call_cost)
        await s.commit()

    # Follow-up call in same day MUST remain blocked because uncertain-billing reservation is held.
    r3 = await _try_reserve("race-req-3-after-timeout")
    assert r3.allowed is False
    assert r3.status == "BLOCKED_BUDGET"

    # 3. Unknown model without registered tariff MUST be rejected as NO_TARIFF (never guessed).
    async with session_maker() as s:
        no_tariff = await AIMemoryRepository(s).reserve_ai_budget(
            user_id=user_id,
            account_id=account_id,
            request_id="unknown-model-req",
            provider="custom",
            model="mystery-unpriced-model-x",
            max_input_tokens=1000,
            max_output_tokens=200,
            now_utc=dec_31,
        )
        await s.commit()
        assert no_tariff.allowed is False
        assert no_tariff.status == "NO_TARIFF"

    # 4. UTC Month Rollover (`2026-12-31T23:55Z` -> `2027-01-01T00:05Z`):
    # Daily & monthly counters reset cleanly while December history stays preserved.
    jan_1 = datetime(2027, 1, 1, 0, 5, tzinfo=timezone.utc)
    async with session_maker() as s:
        jan_spend = await AIMemoryRepository(s).get_spend_summary(account_id, now_utc=jan_1)
        assert jan_spend["billing_month_utc"] == "2027-01"
        assert jan_spend["spent_today"] == 0.0
        assert jan_spend["spent_month"] == 0.0

        jan_res = await AIMemoryRepository(s).reserve_ai_budget(
            user_id=user_id,
            account_id=account_id,
            request_id="jan-1-fresh-quota",
            provider="gemini",
            model="gemini-2.5-flash",
            max_input_tokens=10_000,
            max_output_tokens=2_000,
            now_utc=jan_1,
        )
        assert jan_res.allowed is True
        assert jan_res.usage_record is not None

        settled = await AIMemoryRepository(s).reconcile_ai_usage(
            user_id=user_id,
            usage_id=jan_res.usage_record.usage_id,
            outcome="settled",
            input_tokens=4_000,
            output_tokens=500,
            now_utc=jan_1 + timedelta(seconds=2),
        )
        assert settled is not None
        assert settled.status == "SETTLED"
        expected_actual = compute_ai_cost_usd("gemini-2.5-flash", 4_000, 500)
        assert settled.actual_cost == pytest.approx(expected_actual)
        assert settled.effective_cost == pytest.approx(expected_actual)
        await s.commit()

        # December spend history is still intact when queried for December.
        dec_spend = await AIMemoryRepository(s).get_spend_summary(account_id, now_utc=dec_31)
        assert dec_spend["spent_month"] == pytest.approx(one_call_cost)

    await engine.dispose()


@pytest.mark.asyncio
async def test_m4_worker_ai_fallback_required_hold_and_export_delete_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "m4_worker_flow.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    rate_limiter.reset()
    await dispose_engine()

    factory = get_session_factory()
    async with factory() as sess:
        conn = await sess.connection()
        await conn.run_sync(Base.metadata.create_all)
        await sess.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _register_and_login(client, "worker_m4@example.com")

        # Default: AI is OFF (`ai_usage: null` on `/automation/status`).
        st0 = await client.get("/api/v1/automation/status")
        assert st0.status_code == 200
        assert st0.json()["ai_usage"] is None

        # Start bot in observe mode.
        start_res = await client.post(
            "/api/v1/automation/actions",
            json={"action": "start", "request_id": "m4-w-start", "expected_version": 1},
            headers=csrf,
        )
        assert start_res.status_code == 200

        # Enable AI with deterministic fallback allowed (`ai_requires_opinion=False`) & tight daily limit.
        one_call = compute_ai_cost_usd("gemini-3.5-flash-lite", 2000, 512)
        assert one_call is not None
        pol_res = await client.put(
            "/api/v1/automation/ai-policy",
            json={
                "ai_enabled": True,
                "ai_requires_opinion": False,
                "daily_limit": round(one_call * 1.2, 8),
                "monthly_limit": round(one_call * 5.0, 8),
                "retention_days": 60,
            },
            headers=csrf,
        )
        assert pol_res.status_code == 200, pol_res.text

        now = datetime.now(timezone.utc)
        t_cycle_1 = datetime(now.year, now.month, now.day, 10, 0, tzinfo=timezone.utc)
        t_cycle_2 = datetime(now.year, now.month, now.day, 12, 0, tzinfo=timezone.utc)

        def _timeout_advisor(_s: str, _c: RiskConfig, _snap, _sym: str) -> AIAdviceOutcome:
            raise AIAdvisorTimeoutError("provider_timeout_30s")

        # Cycle 1: Provider times out -> reservation held (`UNCERTAIN_BILLING`), falls back to deterministic!
        async with factory() as sess:
            u = await UserRepository(sess).get_by_email("worker_m4@example.com")
            assert u is not None
            acct = await PortfolioRepository(sess).get_or_create_account(u.id)
            c1 = await evaluate_fixture_cycle(
                sess,
                user_id=u.id,
                account_id=acct.id,
                candles=_make_candles(t_cycle_1),
                now_utc=t_cycle_1 + timedelta(minutes=5),
                proposal_fn=_long_proposal_fn,
                ai_advisor_fn=_timeout_advisor,
            )
            assert c1.status == "completed"
            assert c1.ai_used is False
            assert c1.ai_usage_status == "UNCERTAIN_BILLING"
            assert c1.outcome == "OBSERVED"  # Deterministic fallback ran!

        # Verify live `ai_usage` on `/automation/status` matches the held uncertain-billing reservation!
        st_live = await client.get("/api/v1/automation/status")
        assert st_live.status_code == 200
        live_ai = st_live.json()["ai_usage"]
        assert live_ai is not None
        assert live_ai["currency"] == "USD"
        assert live_ai["spent_today"] == pytest.approx(one_call)
        assert live_ai["spent_month"] == pytest.approx(one_call)

        usage_resp = await client.get("/api/v1/automation/ai-usage")
        assert usage_resp.status_code == 200
        usage_body = usage_resp.json()
        assert usage_body["policy"]["ai_enabled"] is True
        assert usage_body["policy"]["retention_days"] == 60
        assert len(usage_body["items"]) == 1
        assert usage_body["items"][0]["status"] == "UNCERTAIN_BILLING"
        assert usage_body["items"][0]["effective_cost"] == pytest.approx(one_call)

        # Cycle 2: Switch `ai_requires_opinion=True` -> quota now exhausted by held reservation -> MUST HOLD!
        pol2 = await client.put(
            "/api/v1/automation/ai-policy",
            json={"ai_requires_opinion": True},
            headers=csrf,
        )
        assert pol2.status_code == 200

        async with factory() as sess:
            u = await UserRepository(sess).get_by_email("worker_m4@example.com")
            assert u is not None
            acct = await PortfolioRepository(sess).get_or_create_account(u.id)
            c2 = await evaluate_fixture_cycle(
                sess,
                user_id=u.id,
                account_id=acct.id,
                candles=_make_candles(t_cycle_2),
                now_utc=t_cycle_2 + timedelta(minutes=5),
                proposal_fn=_long_proposal_fn,
                ai_advisor_fn=_timeout_advisor,
            )
            assert c2.status == "completed"
            assert c2.ai_used is False
            assert c2.outcome == "HOLD"  # Forced HOLD because strategy requires AI opinion!
            assert "HOLD wajib AI" in c2.reason

        # Verify export returns redacted user-scoped JSON bundle.
        export_res = await client.get("/api/v1/automation/memory/export")
        assert export_res.status_code == 200
        exp = export_res.json()
        assert exp["retention_days"] == 60
        assert len(exp["decisions"]) == 2
        assert len(exp["ai_usage_records"]) >= 2

        # Verify memory delete removes decisions & evaluations while preserving active billing quota!
        del_res = await client.delete("/api/v1/automation/memory", headers=csrf)
        assert del_res.status_code == 200
        del_body = del_res.json()
        assert del_body["deleted_decisions"] == 2
        assert del_body["preserved_active_billing_records"] >= 1

        after_del = await client.get("/api/v1/automation/decisions")
        assert after_del.json()["items"] == []

        # Held uncertain-billing record is STILL preserved so user cannot bypass quota by deleting memory!
        usage_after = await client.get("/api/v1/automation/ai-usage")
        held_rows = [r for r in usage_after.json()["items"] if r["status"] == "UNCERTAIN_BILLING"]
        assert len(held_rows) == 1

    await dispose_engine()


def test_m4_fb04_migration_upgrade_downgrade_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "m4_alembic.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")

    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "custom/storage/migrations"))

    alembic_command.upgrade(cfg, "head")
    alembic_command.downgrade(cfg, "fb03")
    alembic_command.upgrade(cfg, "head")

    import sqlite3

    with sqlite3.connect(db_file) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "ai_usage_records" in tables
        assert "automation_decision_evaluations" in tables
        dec_cols = {row[1] for row in conn.execute("PRAGMA table_info(automation_decisions)")}
        assert {"regime", "factors_json", "ai_usage_id"}.issubset(dec_cols)
        state_cols = {row[1] for row in conn.execute("PRAGMA table_info(automation_states)")}
        assert {"ai_requires_opinion", "ai_budget_version", "ai_retention_days"}.issubset(state_cols)
