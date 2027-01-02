"""Recover the next due paper event from the durable run header on every poll."""

import asyncio

from custom.logging import get_logger
from custom.storage.db import get_session_factory
from custom.storage.repos import m12 as store
from custom.workers import m12_forward as runner

logger = get_logger(__name__)
POLL_SECONDS = 25
CLOSE_DELAY = 20


def due(row, now):
    """Never backfill a missed entry or use prices from the still-open minute."""
    if now < row.started or now > row.end + 600:
        return None
    if now >= row.end:
        return row.end if now >= row.end + CLOSE_DELAY else None
    slot = (now - CLOSE_DELAY) // 300 * 300
    if slot > row.slot and slot != row.pending and now - slot < runner.MAX_DELAY:
        if slot % runner.HOUR == 0 or ((row.control or row.gemini) and slot < row.end - 59):
            return slot
    if not row.probe and now < row.started + 600 and row.slot == row.started:
        return row.started
    return None


async def dispatch(factory):
    async with factory() as session:
        rows = await store.active_schedules(session, runner.DAEMON)

    async def process(row):
        slot = due(row, runner.clock())
        if slot is None:
            return
        try:
            async with factory() as session:
                await runner.handle(session, row.ref, slot)
        except Exception as exc:
            # Handle is idempotent. A transient failure retries inside the original time window.
            logger.warning("M12 observation failed (%s)", type(exc).__name__)

    for offset in range(0, len(rows), 4):
        await asyncio.gather(*(process(row) for row in rows[offset:offset + 4]))


async def serve():
    if not runner.enabled() or runner.target() != runner.DAEMON:
        logger.warning("M12 scheduler configuration incomplete")
        return
    announced = False
    while True:
        try:
            await dispatch(get_session_factory())
            if not announced:
                logger.info("M12 paper scheduler ready")
                announced = True
        except Exception as exc:
            logger.warning("M12 schedule unavailable (%s)", type(exc).__name__)
        await asyncio.sleep(POLL_SECONDS)
