"""One authenticated M9 observe run. No global automation scan or trading maintenance."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
import re
import signal
import time

from custom.api.services.accounts import ensure_utc
from custom.logging import configure_logging, get_logger
from custom.storage.db import dispose_engine, get_session_factory
from custom.storage.repositories import AutomationRepository
from custom.workers.automation_runner import run_account
from custom.workers.market_ingestor import MarketIngestor

logger = get_logger(__name__)
DURATION = timedelta(hours=24)
INTERVAL = 60
WAIT_FOR_START = 1800


def utc_now():
    return datetime.now(timezone.utc)


async def observe_tick(factory, ingestor, request_id, *, clock=utc_now):
    """Return seconds until next poll, or None after cancellation / expiry."""
    async with factory() as session:
        repo = AutomationRepository(session)
        command = await repo.observation_start(request_id)
        if command is None:
            return 0  # Wait for the specific authenticated start, never choose another account.
        uid, aid, version = command.user_id, command.account_id, command.resulting_version
        deadline = ensure_utc(command.created_at) + DURATION
        state = await repo.get_state(uid, aid)
        if not state or state.state != "running" or state.version != version or state.mode != "observe":
            return None
        remaining = (deadline - clock()).total_seconds()
        if remaining <= 0 or state.ai_enabled or state.emergency_stop_ack_required:
            await repo.apply_action(
                user_id=uid, account_id=aid, expected_version=version,
                action="pause", request_id=request_id + "-pause",
            )
            await session.commit()
            logger.info("Observation paused. No further cycles scheduled.")
            return None
        if remaining > DURATION.total_seconds() + 30:
            raise ValueError("Clock mismatch")

    # A slow provider or an expired deadline must not start another evaluation.
    if remaining > 1:
        try:
            async with asyncio.timeout(min(remaining, 45)):
                await ingestor.collect_observation(factory)
        except Exception as exc:
            logger.warning("Observation market refresh failed (%s)", type(exc).__name__)
        now = clock()
        if now < deadline:
            async with asyncio.timeout(min(30, (deadline - now).total_seconds())):
                async with factory() as session:
                    result = await run_account(session, uid, aid, now, observe_version=version)
                    logger.info("Observation heartbeat: %s", result.status)
    return max(0.1, min(INTERVAL, (deadline - clock()).total_seconds()))


async def run(request_id):
    if not re.fullmatch(r"m9-[0-9a-f]{32}", request_id):
        raise SystemExit("Invalid M9 observation request")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    factory = get_session_factory()
    ingestor = MarketIngestor(enable_redis=False)
    started = time.monotonic()
    try:
        # A restart reuses the original server timestamp. The local ceiling also
        # bounds retries when the database is permanently unreachable.
        while not stop.is_set() and time.monotonic() - started < DURATION.total_seconds() + WAIT_FOR_START:
            try:
                delay = await observe_tick(factory, ingestor, request_id)
                if delay is None:
                    return
                if delay == 0:
                    if time.monotonic() - started >= WAIT_FOR_START:
                        return
                    delay = 10
            except Exception as exc:
                logger.warning("Observation poll failed (%s)", type(exc).__name__)
                delay = INTERVAL
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                continue
    finally:
        await dispose_engine()


if __name__ == "__main__":
    configure_logging()
    asyncio.run(run(os.environ.get("ASTERIA_M9_OBSERVE_REQUEST", "")))
