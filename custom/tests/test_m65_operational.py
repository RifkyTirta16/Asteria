"""M6.5 exercises the actual scheduler, deterministic strategy, journal and ledger."""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import func, select

from custom.api.main import app
from custom.api.security import rate_limiter
from custom.api.services.access import SESSION_ENCRYPTION
from custom.api.services.accounts import ensure_utc, risk_config_from_account
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.scripts.local_schema import _alembic, upgrade_local
from custom.storage.db import create_all, dispose_engine, get_session_factory
from custom.storage.models import (
    AIUsageRecord,
    AutomationDecision,
    AutomationDecisionEvaluation,
    AutomationState,
    PaperAccount,
    PaperPosition,
)
from custom.storage.repositories import BYOKRepository, PortfolioRepository, SnapshotRepository
from custom.tests.e2e.conftest import make_synthetic_snapshot
from custom.tests.test_m4_ai_memory_and_budget import _register_and_login
from custom.workers.advisor import request_vote
from custom.workers.automation_runner import closed_snapshot, run_once

UTC = timezone.utc
NOW = datetime.now(UTC).replace(minute=5, second=0, microsecond=0) - timedelta(hours=2)
API = "/api/v1/automation"


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'runner.db'}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("ASTERIA_MASTER_KEY", secrets.token_urlsafe())
    await dispose_engine()
    rate_limiter.reset()
    await create_all()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            client.headers.update(
                await _register_and_login(client, "worker@example.com", secrets.token_urlsafe())
            )
            yield client, get_session_factory()
    finally:
        await dispose_engine()


async def action(client, name, version, **kwargs):
    response = await client.post(
        API + "/actions",
        json={
            "action": name,
            "request_id": secrets.token_hex(10),
            "expected_version": version,
            **kwargs,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def seed(factory, now, *, gap=False):
    market = make_synthetic_snapshot().markets["BTC"]
    for tf, frame in market.timeframes.items():
        step = TIMEFRAME_INTERVAL_MS[tf]
        end = int(now.timestamp() * 1000) // step * step
        for i, candle in enumerate(frame.candles):
            candle.timestamp_ms = end - (len(frame.candles) - i) * step
        # A large move on the incomplete candle must never affect the signal.
        frame.candles.append(frame.candles[-1].model_copy(update={"timestamp_ms": end, "low": 1, "close": 1}))
    if gap:
        market.timeframes["4h"].candles.pop(-5)
    async with factory() as session:
        row = await SnapshotRepository(session).add_market_snapshot(
            symbol="BTC",
            source="ingestor_rest",
            mark_price=market.mark_price,
            recorded_at_utc=now,
            raw_json=market.model_dump(mode="json"),
        )
        await session.commit()
        return row


@pytest.mark.asyncio
async def test_worker_real_strategy_restart_gaps_and_horizon(api):
    client, factory = api
    assert await run_once(factory, now_utc=NOW) == []
    assert (await action(client, "start", 1))["heartbeat_at"] is None
    assert (await run_once(factory, now_utc=NOW))[0].reason == "waiting_for_market"
    await seed(factory, NOW - timedelta(minutes=3))
    assert (await run_once(factory, now_utc=NOW))[0].reason == "stale_market_data"
    await seed(factory, NOW - timedelta(seconds=1), gap=True)
    assert (await run_once(factory, now_utc=NOW))[0].reason == "incomplete_closed_candles"
    row = await seed(factory, NOW)
    snap = closed_snapshot(row, "BTC", NOW)
    assert all(f.last_close > 100 for f in snap.markets["BTC"].timeframes.values())
    (result,) = await run_once(factory, now_utc=NOW)
    assert result.outcome == "OBSERVED" and not result.ai_used
    await dispose_engine()
    factory = get_session_factory()
    assert (await run_once(factory, now_utc=NOW + timedelta(seconds=15)))[0].status == "already_claimed"
    status = (await client.get(API + "/status")).json()
    assert status["last_decision"]["decision_id"] == result.decision_id
    assert datetime.fromisoformat(status["heartbeat_at"]) == NOW + timedelta(seconds=15)
    assert datetime.fromisoformat(status["next_evaluation_at"]) == NOW.replace(minute=0) + timedelta(hours=1)
    await action(client, "pause", 2)
    later = NOW + timedelta(hours=1)
    assert (await run_once(factory, now_utc=later))[0].status == "monitoring"
    await action(client, "emergency_stop", 3)
    assert not await run_once(factory, now_utc=later)
    async with factory() as session:
        assert await session.scalar(select(PaperAccount.cash_balance)) == 10000
        assert await session.scalar(select(func.count(AutomationDecision.id))) == 1
        ev = (await session.scalars(select(AutomationDecisionEvaluation))).one()
        assert ev.position_status == "NOT_EXECUTED" and ev.pnl_after_fees_usd is None
        assert await session.scalar(select(AIUsageRecord.id)) is None
    await run_once(factory, now_utc=NOW + timedelta(days=91))
    async with factory() as session:
        assert await session.scalar(select(AutomationDecision.id)) is None
        assert await session.scalar(select(AutomationDecisionEvaluation.id)) is None
        assert await session.scalar(select(AutomationState.last_decision_json)) is None


@pytest.mark.asyncio
async def test_paper_strategy_utc_funding_stop_and_net_ledger(api):
    client, factory = api
    await action(client, "start", 1, mode="paper")
    await seed(factory, NOW)
    (result,) = await run_once(factory, now_utc=NOW)
    assert result.outcome == "PAPER_ORDER", result
    async with factory() as session:
        repo = PortfolioRepository(session)
        account = await session.scalar(select(PaperAccount))
        pos = await session.get(PaperPosition, result.order_position_id)
        assert pos.automation_decision_id == result.decision_id
        mark = pos.entry_price
        payment = -mark * pos.size_coins * 0.0001
        pos.opened_at_utc = NOW
        await session.commit()
        hour = NOW + timedelta(hours=1)
        for _ in range(2):
            await repo.mark_and_fund(account, {"BTC": mark}, {"BTC": 0.0001}, hour)
            await session.commit()
        assert pos.funding_usd == pytest.approx(payment)
        trades = await repo.evaluate_all_accounts_sl_tp({"BTC": pos.stop_loss})
        assert len(trades) == 1
        trade = trades[0]
        assert trade.close_reason == "STOP_LOSS"
        assert account.cash_balance == pytest.approx(10000 + trade.realized_pnl_usd)
        assert trade.total_funding_usd == pytest.approx(payment)
        ev = await session.scalar(select(AutomationDecisionEvaluation))
        assert ev.decision_id == result.decision_id and ev.position_status == "CLOSED_SL"
        assert ev.pnl_after_fees_usd == pytest.approx(trade.realized_pnl_usd)
        risk = await repo.risk_inputs(account, account.cash_balance, ensure_utc(trade.closed_at_utc))
        assert risk["recent_closed_trades"][0].id == trade.id
        tomorrow = ensure_utc(trade.closed_at_utc) + timedelta(days=1)
        assert (await repo.risk_inputs(account, account.cash_balance, tomorrow))[
            "daily_start_equity_usd"
        ] == account.cash_balance
        assert risk_config_from_account({"min_risk_reward": 3.5}).min_rr_ratio == 3.5
        await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", ["veto", "stop", "timeout", "quota"])
async def test_worker_byok_and_concurrent_stop(api, reply):
    client, factory = api
    await action(client, "start", 1, mode="paper")
    await seed(factory, NOW)
    key = secrets.token_urlsafe()
    async with factory() as session:
        uid = await session.scalar(select(AutomationState.user_id))
        await BYOKRepository(session, SESSION_ENCRYPTION).store_credential(uid, "openai", key)
        await session.commit()
    response = await client.put(
        API + "/ai-policy",
        json={
            "advisor_provider": "openai",
            "ai_enabled": True,
            "ai_requires_opinion": True,
            "daily_limit": 0.000001 if reply == "quota" else 1,
            "monthly_limit": 2,
        },
    )
    assert response.json()["policy"]["advisor_provider"] == "openai"
    calls = []

    async def provider(request):
        calls.append(request.url.host)
        assert request.headers["authorization"] == "Bearer " + key
        assert key.encode() not in request.content
        if reply == "stop":
            await action(client, "emergency_stop", 2)
        if reply == "timeout":
            raise httpx.ReadTimeout(key)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "APPROVE" if reply == "stop" else "HOLD"}}],
                "usage": {"prompt_tokens": 90, "completion_tokens": 2},
            },
        )

    transport = httpx.MockTransport(provider)
    (result,) = await run_once(factory, now_utc=NOW, transport=transport)
    assert result.outcome == ("BLOCKED_STOPPED" if reply == "stop" else "HOLD")
    await run_once(factory, now_utc=NOW, transport=transport)
    assert calls == ([] if reply == "quota" else ["api.openai.com"])
    if reply == "timeout":
        assert result.ai_usage_status == "UNCERTAIN_BILLING"
    elif reply != "quota":
        assert result.ai_used and result.ai_usage_status == "SETTLED"
    assert key not in (await client.get(API + "/ai-usage")).text
    async with factory() as session:
        assert await session.scalar(select(PaperPosition.id)) is None
        assert await session.scalar(select(PaperAccount.cash_balance)) == 10000


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["gemini", "deepseek"])
async def test_other_provider_shapes(provider):
    def respond(req):
        if provider == "gemini":
            assert "x-goog-api-key" in req.headers and not req.url.query
            assert str(req.url).endswith("/models/gemini-3.5-flash-lite:generateContent")
            body = json.loads(req.content.decode("utf-8"))
            gen_cfg = body["generationConfig"]
            assert gen_cfg["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}
            assert "thinkingBudget" not in gen_cfg["thinkingConfig"]
            assert "temperature" not in gen_cfg
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "HOLD"},
                                    {"text": "APPROVE"},
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 12, "totalTokenCount": 14},
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "APPROVE"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 2},
            },
        )

    assert await request_vote(
        provider, secrets.token_urlsafe(), "test", transport=httpx.MockTransport(respond)
    ) == (True, 12, 2)


def test_local_upgrade_recognizes_only_matching_schema(tmp_path):
    db = tmp_path / "local.db"
    _alembic(db, "upgrade", "fb02")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE alembic_version SET version_num='fb01'")
    backup = upgrade_local(db, tmp_path / "private")
    assert backup.stat().st_mode & 0o777 == 0o600
    with sqlite3.connect(backup) as copy:
        assert copy.execute("SELECT version_num FROM alembic_version").fetchone() == ("fb01",)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == ("fb08",)
    assert upgrade_local(db, tmp_path / "private") is None
    _alembic(db, "downgrade", "fb05")
    _alembic(db, "upgrade", "head")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE alembic_version SET version_num='fb01'")
        conn.execute("CREATE TABLE unknown_table(x INTEGER)")
    with pytest.raises(RuntimeError, match="Unknown SQLite schema"):
        upgrade_local(db, tmp_path / "private")


@pytest.mark.asyncio
async def test_worker_real_order_blocked_by_stop_cooldown_and_drawdown(api):
    from custom.storage.models import ClosedTrade

    client, factory = api
    await action(client, "start", 1, mode="paper")
    await seed(factory, NOW)
    async with factory() as session:
        account = await session.scalar(select(PaperAccount))
        session.add(
            ClosedTrade(
                account_id=account.id,
                symbol="BTC",
                side="LONG",
                realized_pnl_usd=-15,
                close_reason="STOP_LOSS",
                closed_at_utc=NOW - timedelta(minutes=30),
            )
        )
        account.peak_equity = 15000
        await session.commit()
    (first,) = await run_once(factory, now_utc=NOW)
    assert first.outcome == "REJECTED" and "cooldown" in first.reason.lower()
    async with factory() as session:
        account = await session.scalar(select(PaperAccount))
        account.day_start_equity = 10000
        account.risk_day_utc = NOW.date().isoformat()
        account.cash_balance = 9500
        repo = PortfolioRepository(session)
        await repo.mark_and_fund(account, {}, {}, NOW)
        assert account.kill_switch_active
        await session.commit()
    next_tick = NOW + timedelta(hours=1)
    await seed(factory, next_tick)
    (second,) = await run_once(factory, now_utc=next_tick)
    assert second.outcome == "BLOCKED_STOPPED"
    async with factory() as session:
        assert await session.scalar(select(PaperPosition.id)) is None
        assert await session.scalar(select(PaperAccount.cash_balance)) == 9500


@pytest.mark.asyncio
async def test_copilot_cannot_confirm_against_stale_snapshot_or_override_fill(api):
    client, factory = api
    now = datetime.now(UTC)
    row = await seed(factory, now)
    ticket = await client.post(
        "/api/v1/copilot/prepare", json={"symbol": "BTC", "side": "LONG", "leverage": 3.0}
    )
    assert ticket.status_code == 200
    input_price = row.mark_price * 1.0001
    params = dict(
        ticket_id=ticket.json()["ticket_id"],
        confirm_token=ticket.json()["confirm_token"],
        current_mark_price=input_price,
    )
    async with factory() as session:
        stored = await SnapshotRepository(session).latest_market("BTC")
        stored.recorded_at_utc = now - timedelta(minutes=15)
        await session.commit()
    assert (await client.post("/api/v1/copilot/confirm", json=params)).status_code == 503
    await seed(factory, datetime.now(UTC))
    assert (await client.post("/api/v1/copilot/confirm", json=params)).status_code == 200
    from custom.api.services.accounts import SLIPPAGE_BPS

    async with factory() as session:
        fill = await session.scalar(select(PaperPosition.entry_price))
        assert fill == pytest.approx(row.mark_price * (1 + SLIPPAGE_BPS / 10000))
