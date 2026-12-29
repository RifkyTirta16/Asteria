"""M9 · 24-hour operations, graceful shutdown, supervisor backoff, and soak monitor tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS, compute_timeframe_indicators
from custom.data.schemas import Candle, OrderbookSummary, PerpMarketData
from custom.scripts.local import SupervisorPolicy, record_incident
from custom.scripts.soak_monitor import (
    probe_once,
    render_soak_markdown,
    summarize_soak_samples,
)
from custom.storage.db import Base
from custom.storage.models import AutomationDecision, PaperAccount, User
from custom.storage.repositories import AutomationRepository, SnapshotRepository
from custom.workers.automation_runner import run_account, run_once

BASE_UTC = datetime(2026, 12, 30, 2, 5, 0, tzinfo=timezone.utc)


def _make_closed_snapshot_json(symbol: str, recorded_at: datetime, price: float = 95000.0) -> dict:
    def _frame(tf: str, count: int):
        step = TIMEFRAME_INTERVAL_MS[tf]
        end_ms = (int(recorded_at.timestamp() * 1000) // step) * step
        candles = []
        for idx in range(count):
            ts_ms = end_ms - (count - idx) * step
            p = price + idx * 10.0
            candles.append(
                Candle(
                    timestamp_ms=ts_ms,
                    open=p - 5.0,
                    high=p + 15.0,
                    low=p - 10.0,
                    close=p + 5.0,
                    volume=100.0 + idx,
                )
            )
        return compute_timeframe_indicators(tf, candles)

    market = PerpMarketData(
        symbol=symbol,
        mark_price=price,
        funding_rate_hourly=0.00001,
        funding_rate_annualized_pct=8.76,
        open_interest_coins=10_526.0,
        open_interest_usd=1_000_000_000.0,
        volume_24h_usd=2_000_000_000.0,
        orderbook=OrderbookSummary(
            best_bid=price - 1.0,
            best_ask=price + 1.0,
            mid_price=price,
            spread_bps=0.2,
            bid_notional_top_n=500_000.0,
            ask_notional_top_n=480_000.0,
            imbalance_ratio=0.02,
            levels=5,
        ),
        timeframes={
            "15m": _frame("15m", 60),
            "1h": _frame("1h", 220),
            "4h": _frame("4h", 220),
        },
    )
    return market.model_dump(mode="json")


@pytest.fixture
async def m9_factory(tmp_path):
    db_file = tmp_path / "m9_ops.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory.begin() as session:
        user = User(email="ops-m9@example.com", password_hash="unused", status="active")
        session.add(user)
        await session.flush()
        account = PaperAccount(
            user_id=user.id,
            name="M9 Paper Account",
            initial_equity=10_000.0,
            cash_balance=10_000.0,
        )
        session.add(account)
        await session.flush()
        repo = AutomationRepository(session)
        state = await repo.get_or_create_state(user.id, account.id)
        state.state = "running"
        state.mode = "observe"
        state.symbol = "BTC"
        state.timeframe = "1h"
    try:
        yield factory, user.id, account.id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_automation_runner_recovers_from_outage_and_restart_is_idempotent(m9_factory):
    factory, user_id, account_id = m9_factory

    # 1. No snapshots yet -> blocked_stale (waiting_for_market)
    res_empty = await run_once(factory, now_utc=BASE_UTC, maintenance=True)
    assert len(res_empty) == 1
    assert res_empty[0].status == "blocked_stale"
    assert res_empty[0].reason == "waiting_for_market"

    # 2. Stale snapshot -> blocked_stale (stale_market_data)
    stale_time = BASE_UTC - timedelta(minutes=10)
    async with factory.begin() as session:
        await SnapshotRepository(session).add_market_snapshot(
            symbol="BTC",
            source="test_m9",
            mark_price=95000.0,
            funding_rate_hourly=0.00001,
            open_interest_usd=1_000_000_000.0,
            volume_24h_usd=2_000_000_000.0,
            spread_bps=0.2,
            imbalance_ratio=0.02,
            regime_1h="ranging",
            recorded_at_utc=stale_time,
            raw_json=_make_closed_snapshot_json("BTC", stale_time),
        )
    res_stale = await run_once(factory, now_utc=BASE_UTC, maintenance=False)
    assert res_stale[0].status == "blocked_stale"
    assert res_stale[0].reason == "stale_market_data"

    # 3. Fresh snapshot arrives -> runner recovers and records exactly 1 decision
    fresh_time = BASE_UTC - timedelta(seconds=10)
    async with factory.begin() as session:
        await SnapshotRepository(session).add_market_snapshot(
            symbol="BTC",
            source="test_m9",
            mark_price=95100.0,
            funding_rate_hourly=0.00001,
            open_interest_usd=1_000_000_000.0,
            volume_24h_usd=2_000_000_000.0,
            spread_bps=0.2,
            imbalance_ratio=0.02,
            regime_1h="ranging",
            recorded_at_utc=fresh_time,
            raw_json=_make_closed_snapshot_json("BTC", fresh_time, price=95100.0),
        )
    res_fresh = await run_once(factory, now_utc=BASE_UTC, maintenance=True)
    assert res_fresh[0].status in {"completed", "skipped"}

    # 4. Simulated restart on the same closed candle -> already_claimed, zero duplicate decisions
    async with factory() as session:
        res_restart = await run_account(session, user_id, account_id, BASE_UTC + timedelta(seconds=15))
    assert res_restart.status == "already_claimed"

    async with factory() as session:
        decision_count = await session.scalar(
            select(func.count(AutomationDecision.id)).where(AutomationDecision.account_id == account_id)
        )
        acct = await session.get(PaperAccount, account_id)
    assert decision_count == 1
    assert acct is not None and acct.cash_balance == pytest.approx(10_000.0)


def test_supervisor_policy_backoff_circuit_breaker_and_incident_log(tmp_path):
    policy = SupervisorPolicy(
        base_backoff_seconds=2.0,
        max_backoff_seconds=60.0,
        max_restarts=4,
        window_seconds=600.0,
    )
    assert [policy.next_backoff_seconds(i) for i in range(1, 8)] == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]

    assert not policy.should_abort([100.0, 200.0, 300.0], now_mono=400.0)
    assert policy.should_abort([100.0, 200.0, 300.0, 350.0], now_mono=400.0)
    # Old restarts outside window do not trigger abort
    assert not policy.should_abort([10.0, 20.0, 30.0, 350.0], now_mono=1000.0)

    log_file = tmp_path / "incidents.jsonl"
    record_incident(log_file, service="ingestor", event="crashed", exit_code=1, backoff_seconds=2.0)
    record_incident(log_file, service="ingestor", event="restarted")
    lines = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["service"] == "ingestor" and lines[0]["event"] == "crashed"
    assert set(lines[0].keys()) == {"timestamp_utc", "service", "event", "exit_code", "backoff_seconds"}


def test_soak_monitor_probe_summary_and_markdown_report(tmp_path):
    db_file = tmp_path / "soak.db"
    db_file.write_bytes(b"x" * 4096)

    t0 = datetime(2026, 12, 30, 0, 0, 0, tzinfo=timezone.utc)

    def make_fetcher(mode: str, sample_now: datetime):
        def _fake(url: str, _timeout: float):
            if url.endswith("/healthz"):
                if mode == "outage":
                    return 0, None, 100.0
                return (
                    200,
                    {
                        "status": "ok",
                        "database_backend": "sqlite",
                        "redis_connected": False,
                        "paper_trading_only": True,
                        "live_execution_hard_disabled": True,
                    },
                    12.5,
                )
            if url.endswith("/readyz"):
                if mode == "outage":
                    return 503, None, 50.0
                return 200, {"status": "ready"}, 10.0
            if mode == "degraded":
                stale_ts = (sample_now - timedelta(minutes=5)).isoformat()
                return 200, {"markets": {"BTC": {"recorded_at_utc": stale_ts}}}, 20.0
            fresh_ts = (sample_now - timedelta(seconds=10)).isoformat()
            return 200, {"markets": {"BTC": {"recorded_at_utc": fresh_ts}}}, 18.0

        return _fake

    s1 = probe_once("http://local", db_path=db_file, fetcher=make_fetcher("healthy", t0), now_utc=t0)
    db_file.write_bytes(b"x" * 6144)
    t1 = t0 + timedelta(minutes=1)
    t2 = t0 + timedelta(minutes=2)
    t3 = t0 + timedelta(minutes=3)
    s2 = probe_once("http://local", db_path=db_file, fetcher=make_fetcher("outage", t1), now_utc=t1)
    s3 = probe_once("http://local", db_path=db_file, fetcher=make_fetcher("degraded", t2), now_utc=t2)
    s4 = probe_once("http://local", db_path=db_file, fetcher=make_fetcher("healthy", t3), now_utc=t3)

    assert [s1["state"], s2["state"], s3["state"], s4["state"]] == [
        "healthy",
        "outage",
        "degraded",
        "healthy",
    ]
    summary = summarize_soak_samples([s1, s2, s3, s4])
    assert summary["total_samples"] == 4
    assert summary["healthy_samples"] == 2
    assert summary["degraded_samples"] == 1
    assert summary["outage_samples"] == 1
    assert summary["availability_pct"] == 75.0
    assert summary["outage_streaks"] == 1
    assert summary["recovery_count"] == 1
    assert summary["db_growth_bytes"] == 2048
    assert summary["paper_only_verified"] is True

    md = render_soak_markdown(summary, incidents=[{"event": "crashed"}, {"event": "restarted"}])
    assert "Laporan Uji Ketahanan (Soak) Asteria · M9" in md
    assert "75.00%" in md
    assert "YA (TERVERIFIKASI)" in md
    assert "1 / 1" in md
