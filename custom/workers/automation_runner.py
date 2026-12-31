"""Run paper automation from the ingestor's shared market plane."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
from datetime import datetime, timedelta, timezone
import signal

from custom.api.services.accounts import ensure_utc
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS, compute_timeframe_indicators
from custom.data.schemas import MarketWhaleSnapshot, OnChainFlowSummary, PerpMarketData
from custom.logging import configure_logging, get_logger
from custom.storage.db import dispose_engine, get_session_factory
from custom.storage.repos.ai_memory import AIMemoryRepository
from custom.storage.repositories import AutomationRepository, SnapshotRepository
from custom.workers.advisor import build_advisor
from custom.workers.autonomous_core import (
    CycleResult,
    evaluate_account_closed_candle,
    validate_closed_candles,
)

logger = get_logger(__name__)
POLL_SECONDS = 15


def closed_snapshot(row, symbol, now):
    """Exclude candles still forming at collection, even if a boundary passed before the poll."""
    if row is None:
        raise ValueError("waiting_for_market")
    recorded = ensure_utc(row.recorded_at_utc)
    if not 0 <= (now - recorded).total_seconds() <= 120:
        raise ValueError("stale_market_data")
    try:
        market = PerpMarketData.model_validate(row.raw_json)
    except ValueError:
        raise ValueError("invalid_market_data") from None
    if market.symbol != symbol or market.mark_price <= 0:
        raise ValueError("invalid_market_data")
    frames = {}
    for tf in ("15m", "1h", "4h"):
        frame = market.timeframes.get(tf)
        if tf == "15m" and frame is None:
            continue
        interval = TIMEFRAME_INTERVAL_MS[tf]
        candles, close, error = validate_closed_candles(
            frame.candles if frame else [], tf, recorded, max_candle_age_seconds=interval / 1000
        )
        if error or (now - close).total_seconds() >= interval / 1000:
            raise ValueError("incomplete_closed_candles")
        if any(
            c.timestamp_ms % interval or not c.low <= min(c.open, c.close) <= max(c.open, c.close) <= c.high
            for c in candles
        ) or any(b.timestamp_ms - a.timestamp_ms != interval for a, b in zip(candles, candles[1:])):
            raise ValueError("invalid_closed_candles")
        frames[tf] = compute_timeframe_indicators(tf, candles)
    market = market.model_copy(update={"timeframes": frames})
    return MarketWhaleSnapshot(
        collected_at_utc=recorded,
        source=row.source,
        symbols=[symbol],
        markets={symbol: market},
        whales=[],
        onchain_flows=OnChainFlowSummary(status="disabled_no_api_key", reason="Market-only automation"),
    )


async def run_account(session, user_id, account_id, now, *, transport=None, observe_version=None):
    repo = AutomationRepository(session)
    state = await repo.get_state(user_id, account_id)
    if state is None or state.state == "stopped":
        return CycleResult(status="skipped_stopped")
    if observe_version is not None and (
        state.version != observe_version or state.mode != "observe" or state.ai_enabled
        or state.state != "running" or state.emergency_stop_ack_required
    ):
        return CycleResult(status="skipped_policy")
    if state.state != "running":
        await repo.pulse(state, now, state.reason)
        await session.commit()
        return CycleResult(status="monitoring")
    row = await SnapshotRepository(session).latest_market(state.symbol)
    try:
        snapshot = closed_snapshot(row, state.symbol, now)
    except ValueError as exc:
        reason = str(exc)
        await repo.pulse(state, now, reason, blocked=True)
        await session.commit()
        return CycleResult(status="blocked_stale", reason=reason)
    candles = snapshot.markets[state.symbol].timeframes[state.timeframe].candles
    close = datetime.fromtimestamp(
        (candles[-1].timestamp_ms + TIMEFRAME_INTERVAL_MS[state.timeframe]) / 1000, timezone.utc
    )
    # Skip the duplicate insert, key decryption and strategy work on ordinary heartbeat ticks.
    if await repo.slot_completed(state, close):
        await repo.pulse(
            state,
            now,
            "running",
            next_close=close + timedelta(milliseconds=TIMEFRAME_INTERVAL_MS[state.timeframe]),
        )
        await session.commit()
        return CycleResult(status="already_claimed")
    if state.reason != "running":
        await repo.pulse(state, now, "running")
    options = {}
    if observe_version is None:
        options = await build_advisor(
            session, state, close, snapshot.markets[state.symbol].timeframes["1h"].regime, transport=transport
        )
    return await evaluate_account_closed_candle(
        session,
        user_id=user_id,
        account_id=account_id,
        candles=candles,
        now_utc=now,
        snapshot=snapshot,
        monitor_positions=False,
        observe_version=observe_version,
        **options,
    )


async def run_once(factory, *, now_utc=None, maintenance=True, transport=None):
    now = ensure_utc(now_utc) if now_utc else datetime.now(timezone.utc)
    async with factory() as session:
        repo = AutomationRepository(session)
        if maintenance:
            await repo.reconcile_pending_claims(now_utc=now)
            await session.commit()
        active = [(s.user_id, s.account_id) for s in await repo.list_active_states()]
    results = []
    for user_id, account_id in active:
        try:
            async with factory() as session:
                results.append(
                    await run_account(
                        session,
                        user_id,
                        account_id,
                        now if now_utc else datetime.now(timezone.utc),
                        transport=transport,
                    )
                )
        except Exception as exc:
            logger.error("Automation cycle failed (%s)", type(exc).__name__)
            results.append(CycleResult(status="failed"))
    async with factory() as session:
        memory = AIMemoryRepository(session)
        await memory.evaluate_due(now)
        if maintenance:
            await memory.apply_retention(now)
        await session.commit()
    return results


async def run(once):
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    if not once:
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop_event.set)
    try:
        factory = get_session_factory()
        last_day = None
        if not once:
            logger.info("Automation runner started (poll=%ss)", POLL_SECONDS)
        while not stop_event.is_set():
            try:
                day = datetime.now(timezone.utc).date()
                results = await run_once(factory, maintenance=last_day != day)
                last_day = day
                if once:
                    logger.info("Automation poll finished: %s", [r.status for r in results])
                    return int(any(r.status == "failed" for r in results))
            except Exception as exc:
                logger.error("Automation poll failed (%s)", type(exc).__name__)
                if once:
                    return 1
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=POLL_SECONDS)
        logger.info("Automation runner stopped cleanly")
        return 0
    finally:
        await dispose_engine()


if __name__ == "__main__":
    configure_logging()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    raise SystemExit(asyncio.run(run(parser.parse_args().once)))
