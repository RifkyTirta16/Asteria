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
    main as soak_main,
    probe_once,
    render_soak_markdown,
    summarize_soak_samples,
)
from custom.storage.db import Base
from custom.storage.models import AutomationDecision, PaperAccount, User
from custom.storage.repositories import AutomationRepository, SnapshotRepository
from custom.workers.automation_runner import closed_snapshot, run_account, run_once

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
    assert summary["elapsed_seconds"] == pytest.approx(180.0)
    assert summary["db_growth_bytes_per_hour"] == pytest.approx(40960.0)
    assert summary["paper_only_verified"] is True

    md = render_soak_markdown(summary, incidents=[{"event": "crashed"}, {"event": "restarted"}])
    assert "Laporan Uji Ketahanan (Soak) Asteria · M9" in md
    assert "75.00%" in md
    assert "YA (TERVERIFIKASI)" in md
    assert "1 / 1" in md
    assert "Evaluasi Kriteria M9-SOAK-24H" in md
    assert "40.0 KiB" in md

    jsonl_path = tmp_path / "soak_samples.jsonl"
    incidents_path = tmp_path / "soak_incidents.jsonl"
    report_path = tmp_path / "soak_report.md"
    jsonl_path.write_text(
        "\n".join(json.dumps(s) for s in (s1, s2, s3, s4)) + "\n",
        encoding="utf-8",
    )
    incidents_path.write_text(
        "\n".join(json.dumps(ev) for ev in ({"event": "crashed"}, {"event": "restarted"})) + "\n",
        encoding="utf-8",
    )
    rc = soak_main(
        [
            "--summarize-only",
            "--jsonl-out",
            str(jsonl_path),
            "--incidents-in",
            str(incidents_path),
            "--report-out",
            str(report_path),
        ]
    )
    assert rc == 0
    written = report_path.read_text(encoding="utf-8")
    assert "Evaluasi Kriteria M9-SOAK-24H" in written
    assert "BERJALAN (4/1400)" in written
    assert not report_path.with_name(report_path.name + ".tmp").exists()


@pytest.mark.asyncio
async def test_m9_snapshot_retention_and_compaction(m9_factory):
    factory, _user_id, _account_id = m9_factory
    now = BASE_UTC
    async with factory() as session:
        repo = SnapshotRepository(session)
        # BTC market snapshots: 30h (delete), 2h (compact raw_json), 1m (keep full)
        await repo.add_market_snapshot(
            symbol="BTC",
            source="ingestor_rest",
            recorded_at_utc=now - timedelta(hours=30),
            mark_price=91000.0,
            raw_json=_make_closed_snapshot_json("BTC", now - timedelta(hours=30), price=91000.0),
        )
        await repo.add_market_snapshot(
            symbol="BTC",
            source="ingestor_rest",
            recorded_at_utc=now - timedelta(hours=2),
            mark_price=94000.0,
            raw_json=_make_closed_snapshot_json("BTC", now - timedelta(hours=2), price=94000.0),
        )
        await repo.add_market_snapshot(
            symbol="BTC",
            source="ingestor_rest",
            recorded_at_utc=now - timedelta(minutes=1),
            mark_price=95000.0,
            raw_json=_make_closed_snapshot_json("BTC", now - timedelta(minutes=1), price=95000.0),
        )
        # SOL single stale snapshot (48h) must remain preserved with full raw_json
        await repo.add_market_snapshot(
            symbol="SOL",
            source="ingestor_rest",
            recorded_at_utc=now - timedelta(hours=48),
            mark_price=180.0,
            raw_json=_make_closed_snapshot_json("SOL", now - timedelta(hours=48), price=180.0),
        )
        # Orderbook L2: 2h (delete), 1m (keep)
        await repo.add_orderbook_l2(
            symbol="BTC",
            recorded_at_utc=now - timedelta(hours=2),
            best_bid=93999.0,
            best_ask=94001.0,
        )
        await repo.add_orderbook_l2(
            symbol="BTC",
            recorded_at_utc=now - timedelta(minutes=1),
            best_bid=94999.0,
            best_ask=95001.0,
        )
        # Whale positions: 0xaaa has 2h (delete) & 1m (keep); 0xbbb has only 3h (keep)
        await repo.add_whale_position(
            address="0xaaa",
            label="Whale A",
            wallet_type="hl",
            recorded_at_utc=now - timedelta(hours=2),
            account_value_usd=1_000_000.0,
            total_notional_usd=500_000.0,
            positions_json=[],
        )
        await repo.add_whale_position(
            address="0xaaa",
            label="Whale A",
            wallet_type="hl",
            recorded_at_utc=now - timedelta(minutes=1),
            account_value_usd=1_050_000.0,
            total_notional_usd=520_000.0,
            positions_json=[],
        )
        await repo.add_whale_position(
            address="0xbbb",
            label="Whale B",
            wallet_type="hl",
            recorded_at_utc=now - timedelta(hours=3),
            account_value_usd=2_000_000.0,
            total_notional_usd=800_000.0,
            positions_json=[],
        )
        # Exchange flows: 2h (delete), 1m (keep)
        await repo.add_exchange_flow(
            status="ok",
            recorded_at_utc=now - timedelta(hours=2),
            net_inflow_eth=10.0,
        )
        await repo.add_exchange_flow(
            status="ok",
            recorded_at_utc=now - timedelta(minutes=1),
            net_inflow_eth=-5.0,
        )
        # Whale deltas: 200h (delete), 12h (keep)
        await repo.add_whale_delta(
            address="0xaaa",
            label="Whale A",
            wallet_type="hl",
            symbol="BTC",
            event_type="open",
            side="long",
            delta_notional_usd=100_000.0,
            new_notional_usd=100_000.0,
            recorded_at_utc=now - timedelta(hours=200),
        )
        await repo.add_whale_delta(
            address="0xaaa",
            label="Whale A",
            wallet_type="hl",
            symbol="BTC",
            event_type="increase",
            side="long",
            delta_notional_usd=50_000.0,
            new_notional_usd=150_000.0,
            recorded_at_utc=now - timedelta(hours=12),
        )
        await session.commit()

    async with factory() as session:
        stats = await SnapshotRepository(session).prune_snapshots(
            now_utc=now,
            market_retention_hours=24.0,
            aux_retention_minutes=30.0,
            whale_delta_retention_hours=168.0,
        )
        await session.commit()

    assert stats == {
        "market_compacted": 1,
        "market_deleted": 1,
        "orderbook_deleted": 1,
        "whale_positions_deleted": 1,
        "exchange_flows_deleted": 1,
        "whale_deltas_deleted": 1,
    }

    async with factory() as session:
        repo = SnapshotRepository(session)
        btc_history = await repo.list_market_history("BTC")
        assert len(btc_history) == 2
        assert btc_history[0].mark_price == pytest.approx(94000.0)
        assert btc_history[0].raw_json == {}
        assert btc_history[1].mark_price == pytest.approx(95000.0)
        assert btc_history[1].raw_json.get("symbol") == "BTC"
        parsed = closed_snapshot(btc_history[1], "BTC", now)
        assert parsed.markets["BTC"].mark_price == pytest.approx(95000.0)

        sol_latest = await repo.latest_market("SOL")
        assert sol_latest is not None
        assert sol_latest.raw_json.get("symbol") == "SOL"

        ob_latest = await repo.latest_orderbook("BTC")
        assert ob_latest is not None and ob_latest.best_bid == pytest.approx(94999.0)

        whales = await repo.latest_whales()
        assert {w.address for w in whales} == {"0xaaa", "0xbbb"}
        whale_a = next(w for w in whales if w.address == "0xaaa")
        assert whale_a.total_notional_usd == pytest.approx(520_000.0)

        flow_latest = await repo.latest_exchange_flow()
        assert flow_latest is not None and flow_latest.net_inflow_eth == pytest.approx(-5.0)

        deltas = await repo.list_whale_deltas()
        assert len(deltas) == 1
        assert deltas[0].new_notional_usd == pytest.approx(150_000.0)

        # Second run at the same timestamp must be idempotent
        second_stats = await repo.prune_snapshots(
            now_utc=now,
            market_retention_hours=24.0,
            aux_retention_minutes=30.0,
            whale_delta_retention_hours=168.0,
        )
        await session.commit()

    assert all(value == 0 for value in second_stats.values())


@pytest.mark.asyncio
async def test_backtest_job_persists_and_reconciles_interrupted_on_restart(m9_factory):
    from custom.storage.repos.backtests import BacktestJobRepository

    factory, user_id, _account_id = m9_factory
    t0 = BASE_UTC

    async with factory() as session:
        repo = BacktestJobRepository(session)
        await repo.create_job(
            job_id="job_done_1",
            user_id=user_id,
            symbol="BTC",
            strategy_profile="regime_filtered",
            days=7,
            now_utc=t0 - timedelta(minutes=30),
        )
        await repo.mark_completed("job_done_1", {"symbol": "BTC"}, now_utc=t0 - timedelta(minutes=29))
        await repo.create_job(
            job_id="job_done_2",
            user_id=user_id,
            symbol="ETH",
            strategy_profile="regime_filtered",
            days=14,
            now_utc=t0 - timedelta(minutes=20),
        )
        await repo.mark_completed("job_done_2", {"symbol": "ETH"}, now_utc=t0 - timedelta(minutes=19))
        await repo.create_job(
            job_id="job_orphan_q",
            user_id=user_id,
            symbol="SOL",
            strategy_profile="baseline_legacy",
            days=7,
            now_utc=t0 - timedelta(minutes=5),
        )
        await repo.create_job(
            job_id="job_orphan_r",
            user_id=user_id,
            symbol="BTC",
            strategy_profile="structural_trend_v2",
            days=30,
            now_utc=t0 - timedelta(minutes=2),
        )
        await repo.mark_running("job_orphan_r")
        await session.commit()

    async with factory() as session:
        repo = BacktestJobRepository(session)
        reconciled = await repo.reconcile_interrupted(now_utc=t0, stale_minutes=0)
        assert reconciled == 2
        await session.commit()

        done_1 = await repo.get_job("job_done_1")
        orphan_q = await repo.get_job("job_orphan_q")
        orphan_r = await repo.get_job("job_orphan_r")
        assert done_1 is not None and done_1.status == "completed"
        assert orphan_q is not None and orphan_q.status == "failed" and orphan_q.error
        assert orphan_r is not None and orphan_r.status == "failed" and orphan_r.error

        pruned = await repo.prune_user_history(user_id, keep=2)
        await session.commit()
        assert pruned == 2
        remaining = await repo.list_for_user(user_id, limit=10)
        assert [j.job_id for j in remaining] == ["job_orphan_r", "job_orphan_q"]


def test_backup_db_online_backup_verify_and_rotation(tmp_path):
    import sqlite3
    import stat
    from custom.scripts.backup_db import main as backup_main

    src = tmp_path / "asteria_test.db"
    out_dir = tmp_path / "backups"
    con = sqlite3.connect(src)
    con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)")
    con.execute("INSERT INTO items (val) VALUES ('paper_only')")
    con.commit()
    con.close()

    for _ in range(3):
        rc = backup_main(["--db-path", str(src), "--out-dir", str(out_dir), "--keep", "2"])
        assert rc == 0

    backups = sorted(out_dir.glob("asteria_test-*.db"))
    assert len(backups) == 2
    assert stat.S_IMODE(backups[-1].stat().st_mode) == 0o600
    assert backup_main(["--verify-only", str(backups[-1])]) == 0

    corrupt = out_dir / "corrupt.db"
    corrupt.write_bytes(b"not a sqlite database")
    assert backup_main(["--verify-only", str(corrupt)]) == 1


def test_sqlite_rotation_only_removes_generated_archives(tmp_path):
    import sqlite3
    from custom.scripts.backup_db import backup_sqlite, verify_sqlite_backup

    db = tmp_path / "work [a] #1.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY)")
    conn.close()
    out = tmp_path / "backups"
    first, _ = backup_sqlite(db, out, keep=1)
    unrelated = out / f"{db.stem}-manual.db"
    unrelated.write_text("manual")
    second, removed = backup_sqlite(db, out, keep=1)
    assert removed == [first]
    assert verify_sqlite_backup(second)
    assert unrelated.read_text() == "manual"


@pytest.mark.asyncio
async def test_expire_for_user_safe_with_loaded_sqlite_orm_rows(m9_factory):
    from custom.storage.repos.backtests import BacktestJobRepository

    factory, user_id, _account_id = m9_factory
    async with factory() as session:
        await BacktestJobRepository(session).create_job(
            job_id="job_stale_loaded",
            user_id=user_id,
            symbol="BTC",
            strategy_profile="regime_filtered",
            days=7,
            now_utc=BASE_UTC - timedelta(minutes=40),
        )
        await session.commit()

    # Populate the SQLAlchemy identity map with SQLite's offset-naive timestamp
    # before invoking expire_for_user() in the exact same session.
    async with factory() as session:
        repo = BacktestJobRepository(session)
        loaded = await repo.get_job("job_stale_loaded")
        assert loaded is not None and loaded.status == "queued"
        await repo.expire_for_user(user_id, expired_before=BASE_UTC - timedelta(minutes=35))
        await session.commit()

    async with factory() as session:
        refreshed = await BacktestJobRepository(session).get_job("job_stale_loaded")
        assert refreshed is not None
        assert refreshed.status == "failed"
        assert refreshed.error and "Batas waktu simulasi terlewati" in refreshed.error
