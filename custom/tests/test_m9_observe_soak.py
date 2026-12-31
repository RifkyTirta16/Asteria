"""Exercise the production observation path with a controlled clock and no network."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from custom.data.schemas import PerpMarketData
from custom.storage.models import (
    AIUsageRecord, AutomationDecision, MarketSnapshot, PaperAccount, PaperPosition,
)
from custom.storage.repositories import AutomationRepository, PortfolioRepository
from custom.tests.test_m9_operations_recovery import (
    BASE_UTC, _make_closed_snapshot_json, m9_factory as _factory_fixture,
)
from custom.workers import automation_runner, market_ingestor, vercel_daemon
from custom.workers.market_ingestor import MarketIngestor
from custom.workers.observe_soak import DURATION, observe_tick

m9_factory = _factory_fixture
REQUEST = "m9-" + "b" * 32


async def start(factory, uid, aid, mode="observe"):
    async with factory.begin() as session:
        repo = AutomationRepository(session)
        state = await repo.get_state(uid, aid)
        state.state = "stopped"
        await session.flush()
        return await repo.apply_action(
            user_id=uid, account_id=aid, action="start", request_id=REQUEST,
            expected_version=state.version, requested_mode=mode, now_utc=BASE_UTC,
        )


@pytest.mark.asyncio
async def test_observe_real_pipeline_closed_slots_no_orders_or_ai_and_absolute_expiry(m9_factory, monkeypatch):
    factory, uid, aid = m9_factory
    await start(factory, uid, aid)
    now = BASE_UTC

    def snapshot(**options):
        assert options["whale_watchlist"] == [] and options["include_etherscan"] is False
        market = PerpMarketData.model_validate(_make_closed_snapshot_json("BTC", now))
        return SimpleNamespace(markets={"BTC": market}, collected_at_utc=now)

    forbidden = AsyncMock(side_effect=AssertionError("private operation in observe"))
    monkeypatch.setattr(market_ingestor, "collect_market_whale_snapshot", snapshot)
    monkeypatch.setattr(PortfolioRepository, "evaluate_all_accounts_sl_tp", forbidden)
    monkeypatch.setattr(market_ingestor, "evaluate_active_alerts", forbidden)
    monkeypatch.setattr(automation_runner, "build_advisor", forbidden)
    # Recreate the process and rerun each hourly slot twice.
    for hour in range(24):
        for minute in (0, 1):
            now = BASE_UTC + timedelta(hours=hour, minutes=minute)
            assert await observe_tick(factory, MarketIngestor(), REQUEST, clock=lambda: now) == 60
    for elapsed in (DURATION, DURATION + timedelta(hours=1)):
        assert await observe_tick(factory, MarketIngestor(), REQUEST, clock=lambda: BASE_UTC + elapsed) is None
    forbidden.assert_not_called()
    async with factory() as session:
        state = await AutomationRepository(session).get_state(uid, aid)
        assert state.state == "paused" and state.mode == "observe"
        decisions = list(await session.scalars(select(AutomationDecision)))
        assert len(decisions) == len({d.candle_close_at for d in decisions}) == 24
        assert all(d.mode == "observe" and d.order_position_id is None for d in decisions)
        for model in (AIUsageRecord, PaperPosition):
            assert await session.scalar(select(func.count()).select_from(model)) == 0
        assert (await session.get(PaperAccount, aid)).cash_balance == 10_000
        history = list(await session.scalars(select(MarketSnapshot).order_by(MarketSnapshot.id)))
        assert len(history) == 48 and all(not r.raw_json for r in history[:-1])
        assert history[-1].raw_json["symbol"] == "BTC"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["other_request", "paper_start", "pause", "ai", "version", "race"])
async def test_observer_does_not_follow_unrelated_state(m9_factory, change):
    factory, uid, aid = m9_factory
    await start(factory, uid, aid, "paper" if change == "paper_start" else "observe")
    async with factory.begin() as session:
        state = await AutomationRepository(session).get_state(uid, aid)
        if change == "pause":
            state.state = "paused"
        if change == "ai":
            state.ai_enabled = True
        if change == "version":
            state.version += 1

    async def market(factory):
        assert change == "race"
        async with factory.begin() as session:
            state = await AutomationRepository(session).get_state(uid, aid)
            state.mode = "paper"
            state.version += 1

    ingestor = SimpleNamespace(collect_observation=market)
    req = "other" if change == "other_request" else REQUEST
    await observe_tick(factory, ingestor, req, clock=lambda: BASE_UTC)
    async with factory() as session:
        state = await AutomationRepository(session).get_state(uid, aid)
        assert state.heartbeat_at is None
        assert await session.scalar(select(func.count()).select_from(AutomationDecision)) == 0
        if change == "ai":
            assert state.state == "paused"


@pytest.mark.asyncio
async def test_telegram_remains_available_without_window_or_on_spawn_failure(monkeypatch):
    monitor = AsyncMock()
    spawn = AsyncMock(side_effect=OSError())
    monkeypatch.setattr(vercel_daemon.telegram_monitor, "run", monitor)
    monkeypatch.setattr(vercel_daemon.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.delenv("ASTERIA_M9_OBSERVE_REQUEST", raising=False)
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    await vercel_daemon.main()
    spawn.assert_not_called()
    monkeypatch.setenv("ASTERIA_M9_OBSERVE_REQUEST", REQUEST)
    await vercel_daemon.main()
    assert monitor.await_count == 2
    env = spawn.call_args.kwargs["env"]
    assert not set(env).intersection({"ASTERIA_TELEGRAM_BOT_TOKEN", "API_JWT_SECRET", "ASTERIA_MASTER_KEY"})
